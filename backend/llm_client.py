"""llm_client.py -- calls to the two model servers, and the Stop button (split from server.py, unchanged).

generate_ex / generate: one chat call to a llama.cpp server (OpenAI-style API), with timeouts and LLMError.
check_stopped / _register_stop / _unregister_stop: a question the user stopped ends before its next model call.
"""

import conversation as conv
import re
import requests
import session_logger
import threading
import time
import understander
from collections import OrderedDict
from contextvars import ContextVar

from config import CONTEXT_TOKENS, CONTEXT_WARN_TOKENS, GENERATION_MAX_TOKENS, LLM_CONNECT_TIMEOUT_S, LLM_TIMEOUT_S, UNDERSTAND_URL, _MODEL_FOR_URL, log


class LLMError(RuntimeError):
    """A failed model call. kind: unreachable | timeout | http | format. user_message is the text for the person."""

    def __init__(self, kind, message, status=None):
        super().__init__(message)
        self.kind, self.status = kind, status

    @property
    def user_message(self):
        if self.kind == "unreachable" or (self.kind == "http" and (self.status or 0) >= 500):
            return conv.UNAVAILABLE_MSG
        if self.kind == "timeout":
            return conv.TIMEOUT_MSG
        return conv.SYSTEM_MSG


# ---- Stop button: the user can stop a question that is still being answered ----
class QuestionStopped(BaseException):
    """The user pressed Stop. A BaseException on purpose: the pipeline's many `except Exception` blocks must let it
    through instead of turning it into an error answer. Caught only in _handle()."""


_STOP_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
_running = {}                     # client_request_id -> {"user_id", "event"} for questions being answered now
_stopped_early = OrderedDict()    # Stop that arrived before its question: client_request_id -> (user_id, time)
_running_lock = threading.Lock()
_turn_stop = ContextVar("turn_stop", default=None)    # this request's stop flag (threading.Event) or None


def check_stopped():
    """Raises QuestionStopped when the user pressed Stop for the current question. Called before every model call
    and while waiting for a free slot; a model call already running finishes first (a few seconds at most)."""
    ev = _turn_stop.get()
    if ev is not None and ev.is_set():
        session_logger.log_event("stopped", note="stopped by the user")
        raise QuestionStopped()


def _llm_failed(model, purpose, t0, error, kind=None):
    session_logger.log_event("llm_error", purpose=purpose, model=model, error_kind=kind,
                             seconds=round(time.time() - t0, 2), error=error)


def generate_ex(url, prompt, max_new_tokens=GENERATION_MAX_TOKENS, purpose=""):
    """Greedy (temperature 0) single-turn call to an OpenAI-compatible chat endpoint. Returns (text, info);
    info["cut_off"] is True when the model stopped because it ran out of tokens."""
    model = _MODEL_FOR_URL.get(url, "default")
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_new_tokens,
        "temperature": 0,
        "stream": False,
    }
    check_stopped()                                   # Stop pressed: no new model call
    t0 = time.time()
    try:
        r = requests.post(url, json=payload, timeout=(LLM_CONNECT_TIMEOUT_S, LLM_TIMEOUT_S))
        r.raise_for_status()
        data = r.json()
        text = data["choices"][0]["message"]["content"].strip()
        finish = data["choices"][0].get("finish_reason")
    except requests.ConnectionError as e:        # includes ConnectTimeout: the server could not be reached at all
        _llm_failed(model, purpose, t0, f"cannot connect: {str(e)[:250]}", "unreachable")
        raise LLMError("unreachable", f"Cannot reach the LLM endpoint {url}: {str(e)[:250]}")
    except requests.Timeout:                     # connected, but no answer within LLM_TIMEOUT_S
        _llm_failed(model, purpose, t0, f"no answer within {LLM_TIMEOUT_S}s", "timeout")
        raise LLMError("timeout", f"LLM endpoint gave no answer within {LLM_TIMEOUT_S}s: {url}")
    except requests.HTTPError as e:
        status = e.response.status_code if e.response is not None else None
        body = ""
        try:
            body = (e.response.text or "").strip()[:500]           # the reason (e.g. "prompt too long") is in the body
        except Exception:
            pass
        _llm_failed(model, purpose, t0, f"HTTP {status}: {body}", "http")
        raise LLMError("http", f"LLM endpoint returned HTTP {status}: {body}", status)
    except requests.RequestException as e:
        _llm_failed(model, purpose, t0, str(e)[:300], "http")
        raise LLMError("http", f"Could not call LLM endpoint {url}: {e}")
    except (KeyError, IndexError, ValueError, TypeError):
        _llm_failed(model, purpose, t0, "unexpected response format", "format")
        raise LLMError("format", f"Unexpected response format from LLM endpoint {url}")

    usage = data.get("usage") or {}
    pt = usage.get("prompt_tokens")
    log.info(f"LLM call [{model}] {time.time() - t0:.1f}s prompt_tokens={pt if pt is not None else '?'} "
             f"completion_tokens={usage.get('completion_tokens', '?')}")
    session_logger.log_event("llm_call", purpose=purpose, model=model, seconds=round(time.time() - t0, 2),
                             prompt_tokens=pt, completion_tokens=usage.get("completion_tokens"),
                             max_tokens=max_new_tokens, finish_reason=finish, output=text[:300])
    if isinstance(pt, int) and pt > CONTEXT_WARN_TOKENS:
        log.warning(f"prompt is {pt} tokens -- close to the {CONTEXT_TOKENS}-token context limit")
    ct = usage.get("completion_tokens")
    cut = finish == "length" or (isinstance(ct, int) and ct >= max_new_tokens)
    return text, {"finish_reason": finish, "completion_tokens": ct, "cut_off": cut}


def generate(url, prompt, max_new_tokens=GENERATION_MAX_TOKENS, purpose=""):
    """Same as generate_ex, returning only the text."""
    return generate_ex(url, prompt, max_new_tokens, purpose)[0]


def _ping(url):
    base = url.split("/v1/")[0]
    last = "unreachable"
    for path in ("/health", "/v1/models"):
        try:
            r = requests.get(base + path, timeout=8)
            if r.ok:
                return "ok"
            last = f"http {r.status_code} on {path}"
        except Exception as e:
            last = f"unreachable ({e.__class__.__name__})"
    return last



def _warm_models():
    """One tiny call at start-up so the model server has the understander's long fixed prompt ready: the first real
    question then takes ~5 s instead of ~18 s. Failure is only logged."""
    try:
        t0 = time.time()
        generate_ex(UNDERSTAND_URL, understander.build_prompt("hello", [], []), max_new_tokens=1, purpose="warmup")
        log.info(f"model warm-up done in {time.time() - t0:.1f}s")
    except Exception as e:
        log.warning(f"model warm-up skipped: {e}")



STOPPED_MSG = "Stopped."


def _register_stop(client_request_id, user):
    """Gives this question a stop flag the user can set with POST /stop. Returns the id, or None (no Stop)."""
    cid = client_request_id if isinstance(client_request_id, str) and _STOP_ID_RE.match(client_request_id) else None
    if cid is None:
        _turn_stop.set(None)
        return None
    ev = threading.Event()
    uid = getattr(user, "user_id", None)
    with _running_lock:
        early = _stopped_early.pop(cid, None)
        if early and early[0] == uid:        # Stop was pressed before the question reached the server
            ev.set()
        _running[cid] = {"user_id": uid, "event": ev}
    _turn_stop.set(ev)
    session_logger.note(client_request_id=cid)        # LOGS: links this question to a later Stop / Delete
    return cid


def _unregister_stop(cid):
    if cid:
        with _running_lock:
            _running.pop(cid, None)
    _turn_stop.set(None)
