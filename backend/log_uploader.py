"""
log_uploader.py -- keeps the Copilot's logs safe in S3 and makes failures easy to find.

Why: the logs (see session_logger.py) are written to the server's own disk. On a redeploy or a new container that disk
is wiped, and with several servers the logs are spread over machines. This module copies them to one S3 folder, so a
developer can find "the error user X had on 4 Dec" days later (with the AI team's Log Viewer). It is NOT for restoring chats.

Two parts:
  1. Small index files, always written locally (also when uploading is off):
       index_errors_<YYYYmmdd>.jsonl     one line per failed question (error answer, exception, or "Shall I try again?")
       index_feedback_<YYYYmmdd>.jsonl   one line per thumbs up / down / removed rating
     Each line has the Ref (= request id, shown to the user), the user, the question and where the full log is.
  2. Uploading (whenever LOG_S3_BUCKET is not empty): every LOG_UPLOAD_MINUTES, and once more when the server stops, every
     changed log file is copied to S3. A file is sent again only when it changed (state in <LOG_DIR>/.upload_state.json).

S3 layout (prefix = LOG_S3_PREFIX, e.g. "copilot-logs/demo/" or "copilot-logs/prod/"):
    <prefix>2026/12/04/user=<user_id>/session_20261204-165236_a6288c7a.jsonl   full log of one chat session
    <prefix>index/errors/2026-12-04/<server>.jsonl                             failures of that day (this server)
    <prefix>index/feedback/2026-12-04/<server>.jsonl                           feedback of that day (this server)
    <prefix>server/2026-12-04/<server>.log                                     the normal server log of that day
  <server> = LOG_HOST or the machine name, so several servers never overwrite each other.
  Not uploaded: the .txt copies (same content as .jsonl), feedback.jsonl / audit.jsonl (covered by the index files and
  kept locally), and test-bench output.

Settings (.env):
    LOG_S3_BUCKET        bucket name (default "dev-closemore"); set it EMPTY in .env to switch uploading off
    LOG_S3_PREFIX        folder in the bucket (default "copilot-logs/prod/"). NEVER inside the documents folder
                         (DOCS_PREFIX): the document indexer would try to read the logs.
    LOG_UPLOAD_MINUTES   how often to upload (default 20)
    LOG_S3_KMS_KEY       optional KMS key id / ARN: files are encrypted with it (only people allowed to use that key
                         can read them). Without it S3's own encryption (AES-256) is used.
    LOG_HOST             optional server name for the S3 paths (default: the machine name)
    LOG_UNKNOWN_USER     folder name for session logs that do not say who asked (logs written before 2026-12-04);
                         default "unknown". The demo uses "testing-user".

Never breaks a request: every problem here is a warning in server.log and is otherwise ignored.
Run once by hand:  python log_uploader.py          (uploads what changed, prints the result)
"""

import atexit
import json
import logging
import os
import re
import socket
import threading
import time
from datetime import datetime

try:                                       # when run by hand; the server has loaded .env already
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

import session_logger

_log = logging.getLogger("copilot")

# Defaults for production, written here on purpose (none of them is a secret). A line in .env overrides each one.
# To switch the upload OFF (e.g. on a developer laptop), put an empty line in .env:  LOG_S3_BUCKET=
LOG_S3_BUCKET = os.environ.get("LOG_S3_BUCKET", "dev-closemore").strip()
LOG_S3_PREFIX = os.environ.get("LOG_S3_PREFIX", "copilot-logs/prod/").strip()
LOG_S3_KMS_KEY = os.environ.get("LOG_S3_KMS_KEY", "").strip()
AWS_REGION = os.environ.get("AWS_REGION", "ap-south-1")
try:
    LOG_UPLOAD_MINUTES = max(1.0, float(os.environ.get("LOG_UPLOAD_MINUTES", "20")))
except ValueError:
    LOG_UPLOAD_MINUTES = 20.0
STATE_FILE = ".upload_state.json"

_index_lock = threading.Lock()
_upload_lock = threading.Lock()
_stop = threading.Event()
_thread = None
_client = None


def _prefix():
    p = LOG_S3_PREFIX.lstrip("/")
    return p if not p or p.endswith("/") else p + "/"


def _host():
    return _safe(os.environ.get("LOG_HOST", "").strip() or socket.gethostname() or "server")


def _safe(text, limit=64):
    """A piece of an S3 path: letters, digits and @ . _ - only."""
    return re.sub(r"[^A-Za-z0-9@._-]", "_", str(text or ""))[:limit] or "unknown"


def enabled():
    return bool(LOG_S3_BUCKET)


# ============================================================ which file goes where in S3
_SESSION_RE = re.compile(r"^session_(\d{4})(\d{2})(\d{2})(?:-\d{6})?_[A-Za-z0-9_-]+\.jsonl$")
_INDEX_RE = re.compile(r"^index_(errors|feedback)_(\d{4})(\d{2})(\d{2})\.jsonl$")
_SERVER_LOG_RE = re.compile(r"^server\.log(?:\.(\d{4}-\d{2}-\d{2}))?$")


def _first_user(path):
    """The user of a session file: user_id of its first record that has one (one chat session = one user)."""
    try:
        with open(path, encoding="utf-8") as f:
            for _, line in zip(range(20), f):
                try:
                    uid = json.loads(line).get("user_id")
                except ValueError:
                    continue
                if uid:
                    return uid
    except OSError:
        pass
    return None


def key_for(path):
    """The S3 key for a local log file, or None when the file is not uploaded."""
    name = os.path.basename(path)
    m = _SESSION_RE.match(name)
    if m:
        y, mo, d = m.groups()
        user = "_nosession" if name.endswith("_nosession.jsonl") else _safe(
            _first_user(path) or os.environ.get("LOG_UNKNOWN_USER", "").strip() or "unknown")
        return f"{_prefix()}{y}/{mo}/{d}/user={user}/{name}"
    m = _INDEX_RE.match(name)
    if m:
        kind, y, mo, d = m.groups()
        return f"{_prefix()}index/{kind}/{y}-{mo}-{d}/{_host()}.jsonl"
    m = _SERVER_LOG_RE.match(name)
    if m:
        day = m.group(1) or datetime.now().strftime("%Y-%m-%d")
        return f"{_prefix()}server/{day}/{_host()}.log"
    return None


# ============================================================ index files (always written locally)
def is_failure(record):
    """A question that went wrong: an error answer, an exception, or an answer that offered "Shall I try again?"."""
    return (record.get("route") == "ERROR" or record.get("outcome") not in (None, "ok")
            or bool(record.get("offered_retry")))


def _last_error(record):
    for e in reversed(record.get("events") or []):
        if e.get("kind") in ("error", "llm_error"):
            return e.get("error") or e.get("error_kind")
    return record.get("sql_error")


def _append_index(kind, line):
    path = os.path.join(session_logger.LOG_DIR, f"index_{kind}_{datetime.now().strftime('%Y%m%d')}.jsonl")
    with _index_lock:
        os.makedirs(session_logger.LOG_DIR, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")


def _on_record(record, base):
    """session_logger calls this after writing each question's record."""
    if not is_failure(record):
        return
    log_file = base + ".jsonl"
    _append_index("errors", {
        "ref": record.get("request_id"), "time": record.get("time"), "user_id": record.get("user_id"),
        "role": record.get("role"), "session_id": record.get("session_id"), "question": record.get("question"),
        "route": record.get("route"), "outcome": record.get("outcome"), "error": _last_error(record),
        "offered_retry": bool(record.get("offered_retry")), "total_ms": record.get("total_ms"),
        "log_file": os.path.basename(log_file), "log_key": key_for(log_file)})


def record_feedback(feedback):
    """Called by POST /feedback after the rating was saved. Never raises."""
    try:
        log_file = session_logger.session_file(feedback.get("session_id"))
        _append_index("feedback", {
            "ref": feedback.get("request_id"), "time": feedback.get("ts"), "rating": feedback.get("rating"),
            "comment": feedback.get("comment"), "user_id": feedback.get("user_id"), "role": feedback.get("role"),
            "session_id": feedback.get("session_id"), "question": feedback.get("question"),
            "route": feedback.get("route"), "asked_at": feedback.get("asked_at"),
            "log_file": os.path.basename(log_file) if log_file else None,
            "log_key": key_for(log_file) if log_file else None})
    except Exception as e:
        _log.warning(f"could not write the feedback index: {e}")


session_logger.add_listener(_on_record)


# ============================================================ upload
def _s3():
    global _client
    if _client is None:
        import boto3
        _client = boto3.client("s3", region_name=AWS_REGION)
    return _client


def _encryption():
    if LOG_S3_KMS_KEY:
        return {"ServerSideEncryption": "aws:kms", "SSEKMSKeyId": LOG_S3_KMS_KEY}
    return {"ServerSideEncryption": "AES256"}


def _load_state(folder):
    try:
        with open(os.path.join(folder, STATE_FILE), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save_state(folder, state):
    tmp = os.path.join(folder, STATE_FILE + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(tmp, os.path.join(folder, STATE_FILE))


def upload_changed():
    """Uploads every log file that changed since its last upload. Returns {"uploaded": n, "failed": n}."""
    result = {"uploaded": 0, "failed": 0}
    if not enabled():
        return result
    folder = session_logger.LOG_DIR
    if not os.path.isdir(folder):
        return result
    with _upload_lock:
        state = _load_state(folder)
        for name in sorted(os.listdir(folder)):
            path = os.path.join(folder, name)
            if not os.path.isfile(path):
                continue
            key = key_for(path)
            if not key:
                continue
            try:
                st = os.stat(path)
                stamp = [st.st_mtime, st.st_size, key]
                if state.get(name) == stamp:
                    continue
                with open(path, "rb") as f:
                    body = f.read()
                _s3().put_object(Bucket=LOG_S3_BUCKET, Key=key, Body=body,
                                 ContentType="text/plain; charset=utf-8", **_encryption())
                state[name] = stamp
                result["uploaded"] += 1
            except Exception as e:
                result["failed"] += 1
                _log.warning(f"log upload failed for {name}: {e.__class__.__name__}: {str(e)[:200]}")
        try:
            _save_state(folder, state)
        except OSError as e:
            _log.warning(f"could not save the log upload state: {e}")
    if result["uploaded"] or result["failed"]:
        _log.info(f"log upload: {result['uploaded']} file(s) sent, {result['failed']} failed")
    return result


def _loop():
    while not _stop.wait(LOG_UPLOAD_MINUTES * 60):
        try:
            upload_changed()
        except Exception as e:
            _log.warning(f"log upload round failed: {e}")


def start():
    """Starts the background upload (no-op when LOG_S3_BUCKET is empty or it already runs)."""
    global _thread
    if not enabled() or _thread is not None:
        return False
    for name, default in (("DOCS_PREFIX", "rbac-demo/"), ("WEBSITE_DOCS_PREFIX", "")):
        docs_prefix = os.environ.get(name, default).strip().lstrip("/")
        if docs_prefix and _prefix().startswith(docs_prefix):
            _log.error(f"LOG_S3_PREFIX {_prefix()!r} is inside the documents folder {docs_prefix!r} ({name}): log "
                       "upload is OFF (the document indexer would read the logs). Choose another LOG_S3_PREFIX.")
            return False
    _thread = threading.Thread(target=_loop, name="log-uploader", daemon=True)
    _thread.start()
    atexit.register(stop)
    _log.info(f"log upload ON: s3://{LOG_S3_BUCKET}/{_prefix()} every {LOG_UPLOAD_MINUTES:g} min")
    return True


def stop():
    """Stops the background upload and sends what changed one last time."""
    global _thread
    if _thread is None:
        return
    _stop.set()
    _thread = None
    try:
        upload_changed()
    except Exception as e:
        _log.warning(f"final log upload failed: {e}")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if not enabled():
        print("LOG_S3_BUCKET is empty: nothing to upload. Set it in .env (see the top of this file).")
    else:
        print(f"Uploading changed files from {session_logger.LOG_DIR!r} to s3://{LOG_S3_BUCKET}/{_prefix()}")
        print(upload_changed())
