"""turn_state.py -- what one request remembers while it is answered (split from server.py, unchanged).

ContextVars, so questions answered at the same time never mix: names found, "which one?" choices, people in the
answer, the BOTH split. _InBackground runs the document part of a BOTH question in a thread with a copy of them.
_rag_sources (the document sources) is an RBAC/SOURCES item and stays in server.py.
"""

import copilot_rbac as rbac
import hashlib
import log_uploader
import session_store
import threading
from contextvars import ContextVar, copy_context


def _store_key(session_id):
    """Server-side session data is kept per USER + session id, so another user's session id never reads it."""
    sid, user = session_store.valid_id(session_id), rbac.request_user()
    if not sid or user is None or not getattr(user, "user_id", None):
        return None
    return "u" + hashlib.sha256(f"{user.user_id}\x00{sid}".encode("utf-8")).hexdigest()[:40]



def _set_pending(key, pend):
    """session_store.set_pending, keeping this turn's BOTH split with the "which one?" question, so the answer to it
    runs the CRM part and the document part separately again (instead of the CRM part only)."""
    split = _turn_split.get()
    if split and not pend.get("split"):
        pend = dict(pend, split=list(split))
    session_store.set_pending(key, pend)



_turn_entities: ContextVar = ContextVar("turn_entities", default=None)   # people / deals this question was about (Phase 4D)
_turn_key: ContextVar = ContextVar("turn_key", default=None)             # user + session key of this request
_turn_notes: ContextVar = ContextVar("turn_notes", default=None)         # "Showing results for ..." lines for this answer
_turn_choices: ContextVar = ContextVar("turn_choices", default=None)     # clickable "which one?" choices for this answer
_turn_deal_counts: ContextVar = ContextVar("turn_deal_counts", default=None)   # user id -> deals THIS user can see (from "which one?")
_turn_pinned: ContextVar = ContextVar("turn_pinned", default=None)       # people already chosen for this question (never ask again)
_turn_people: ContextVar = ContextVar("turn_people", default=None)       # several people in one answer: [{letter, id, name, label}]
_turn_choice_prompt: ContextVar = ContextVar("turn_choice_prompt", default=None)   # short "which one?" line when choices are sent
_turn_letter_pin: ContextVar = ContextVar("turn_letter_pin", default=None)   # "deals of A, H": the people + text for templates
_turn_letter_table: ContextVar = ContextVar("turn_letter_table", default=None)   # a NEW letter list this turn (every choice)
_turn_split: ContextVar = ContextVar("turn_split", default=None)   # BOTH split (CRM part, document part, whole question)


def _note_entities(entities):
    """Remember which people / deals this question used (not the person asking: "my deals" must not become "his deals")."""
    bucket = _turn_entities.get()
    if bucket is None:
        return
    for e in entities or ():
        if e is not None and e.detail != "the person asking" and (e.kind, e.id) not in {(x.kind, x.id) for x in bucket}:
            bucket.append(e)



class _InBackground:
    """Runs fn(*args) in a thread with a copy of this request's context (user, log, Stop flag). result() waits and
    returns its value, or raises its error (QuestionStopped and model errors included) in the caller's thread."""

    def __init__(self, fn, *args):
        self._value = self._error = None
        ctx = copy_context()
        self._thread = threading.Thread(target=self._run, args=(ctx, fn, args), name="both-documents", daemon=True)
        self._thread.start()

    def _run(self, ctx, fn, args):
        try:
            self._value = ctx.run(fn, *args)
        except BaseException as e:               # handed to the caller, never lost
            self._error = e

    def result(self):
        self._thread.join()
        if self._error is not None:
            raise self._error
        return self._value



# LOGS: the answer of the current request, so a failed one gets error_ref ("Ref: ..." in the UI). ask() writes the log
# right after _handle() returns; this listener runs at that moment, in the same request.
_turn_response = ContextVar("turn_response", default=None)


def _mark_failure(record, _base):
    resp = _turn_response.get()
    if resp is not None and record.get("request_id") == getattr(resp, "request_id", None)             and log_uploader.is_failure(record):
        resp.error_ref = record["request_id"]
