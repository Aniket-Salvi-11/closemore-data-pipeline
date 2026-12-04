"""
log_store.py -- the search behind the Log Viewer (app.py). Reads the Copilot's logs from S3 (or a local logs folder).

What it reads (written by log_uploader.py on the server):
    <prefix>YYYY/MM/DD/user=<user_id>/session_*.jsonl     full log of each chat session, one JSON record per question
    <prefix>index/errors/YYYY-MM-DD/<server>.jsonl        failed questions (Ref, user, question, error, where the log is)
    <prefix>index/feedback/YYYY-MM-DD/<server>.jsonl      thumbs up / down (latest line per Ref is the current rating)
What it writes: only an access record per log opened, copilot-access/<env>/YYYY-MM-DD/<time>_<id>.json (who, when,
what). Kept outside copilot-logs/ so it can be kept longer than the logs (see access_prefix).

No Streamlit here, so it can be tested on its own (test_log_store.py).
"""

import getpass
import json
import os
import sys
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import log_uploader      # noqa: E402  (key_for: the same S3 paths the server uses)
import session_logger    # noqa: E402  (render_text: the same readable format as the local .txt logs)

MAX_FILES = 3000          # a search reads at most this many session files (narrow the dates or pick a user)


# ============================================================ where the logs are
class S3Store:
    def __init__(self, bucket, prefix, client=None, region=None):
        self.bucket, self.prefix = bucket, _norm(prefix)
        if client is None:
            import boto3
            client = boto3.client("s3", region_name=region or os.environ.get("AWS_REGION", "ap-south-1"))
        self.client = client

    def list_keys(self, prefix):
        keys = []
        for page in self.client.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=prefix):
            keys += [o["Key"] for o in page.get("Contents", [])]
        return keys

    def read(self, key):
        return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read().decode("utf-8", "replace")

    def write(self, key, text):
        self.client.put_object(Bucket=self.bucket, Key=key, Body=text.encode("utf-8"),
                               ContentType="application/json", ServerSideEncryption="AES256")

    def who(self):
        try:
            import boto3
            return boto3.client("sts").get_caller_identity()["Arn"]
        except Exception:
            return f"unknown ({getpass.getuser()})"

    def describe(self):
        return f"s3://{self.bucket}/{self.prefix}"


class LocalStore:
    """The server's own logs folder, seen with the same paths as in S3 (for the demo, or when S3 is off)."""

    def __init__(self, folder, prefix):
        self.folder, self.prefix = folder, _norm(prefix)

    def _map(self):
        old = log_uploader.LOG_S3_PREFIX
        log_uploader.LOG_S3_PREFIX = self.prefix
        try:
            out = {}
            for name in os.listdir(self.folder) if os.path.isdir(self.folder) else []:
                path = os.path.join(self.folder, name)
                key = log_uploader.key_for(path) if os.path.isfile(path) else None
                if key:
                    out[key] = path
            access = os.path.join(self.folder, "_access")      # "who opened which log" records, same keys as in S3
            for root, _dirs, files in os.walk(access):
                for name in files:
                    path = os.path.join(root, name)
                    out["/".join(os.path.relpath(path, access).split(os.sep))] = path
            return out
        finally:
            log_uploader.LOG_S3_PREFIX = old

    def list_keys(self, prefix):
        return sorted(k for k in self._map() if k.startswith(prefix))

    def read(self, key):
        path = self._map().get(key)
        if path is None:
            raise FileNotFoundError(key)
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()

    def write(self, key, text):
        path = os.path.join(self.folder, "_access", *key.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def who(self):
        return f"local:{getpass.getuser()}"

    def describe(self):
        return f"local folder {os.path.abspath(self.folder)}"


def _norm(prefix):
    p = (prefix or "").strip().lstrip("/")
    return p if not p or p.endswith("/") else p + "/"


# ============================================================ search
@dataclass
class Filters:
    date_from: date
    date_to: date
    user: str = ""                 # exact user id, "" = everyone
    ref: str = ""                  # a Ref (request id) the user reported
    only_errors: bool = False
    only_thumbs_down: bool = False
    routes: list = field(default_factory=list)    # e.g. ["SQL", "RAG"]; empty = all
    word: str = ""                 # a word in the question (any case)


def days(date_from, date_to, limit=92):
    if date_to < date_from:
        date_from, date_to = date_to, date_from
    n = min((date_to - date_from).days, limit - 1)
    return [date_to - timedelta(days=i) for i in range(n + 1)]       # newest first


def _jsonl(text):
    out = []
    for line in text.splitlines():
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


def load_index(store, kind, day_list):
    lines = []
    for d in day_list:
        for key in store.list_keys(f"{store.prefix}index/{kind}/{d.isoformat()}/"):
            lines += _jsonl(store.read(key))
    return lines


def ratings(store, day_list):
    """Ref -> latest feedback line (the current rating; "none" = removed)."""
    latest = {}
    for line in sorted(load_index(store, "feedback", day_list), key=lambda x: str(x.get("time") or "")):
        if line.get("ref"):
            latest[line["ref"]] = line
    return latest


def users(store, day_list):
    """User ids that have logs on these days (from the folder names)."""
    found = set()
    for d in day_list:
        for key in store.list_keys(f"{store.prefix}{d:%Y/%m/%d}/"):
            part = key.split("/")[-2]
            if part.startswith("user="):
                found.add(part[5:])
    return sorted(found)


def _session_keys(store, day_list, user=""):
    keys = []
    for d in day_list:
        sub = f"{store.prefix}{d:%Y/%m/%d}/" + (f"user={log_uploader._safe(user)}/" if user else "")
        keys += [k for k in store.list_keys(sub) if k.endswith(".jsonl")]
    return keys


def _row(rec, log_key, rating=None):
    return {
        "time": str(rec.get("time") or "")[:19].replace("T", " "),
        "user": rec.get("user_id") or "",
        "role": rec.get("role") or "",
        "ref": rec.get("request_id") or rec.get("ref") or "",
        "route": rec.get("route") or "",
        "outcome": rec.get("outcome") or "",
        "failed": log_uploader.is_failure(rec) if "events" in rec else True,
        "seconds": round((rec.get("total_ms") or 0) / 1000, 1),
        "rating": (rating or {}).get("rating") if (rating or {}).get("rating") != "none" else None,
        "comment": (rating or {}).get("comment"),
        "question": rec.get("question") or "",
        "error": log_uploader._last_error(rec) if "events" in rec else rec.get("error"),
        "log_key": log_key,
    }


def _keep(row, f):
    if f.user and row["user"] != f.user:
        return False
    if f.routes and row["route"] not in f.routes:
        return False
    if f.word and f.word.lower() not in row["question"].lower():
        return False
    if f.only_errors and not row["failed"]:
        return False
    if f.only_thumbs_down and row["rating"] != "down":
        return False
    return True


def search(store, f):
    """Matching questions, newest first. Returns (rows, note); note says when the search was cut short."""
    day_list = days(f.date_from, f.date_to)
    rated = ratings(store, day_list)
    ref = f.ref.strip().lower()
    note = ""

    # Fast paths: the small index files know where each failure / rated answer is.
    if ref or f.only_errors or f.only_thumbs_down:
        index_rows = []
        if ref or f.only_errors:
            index_rows += [_row(x, x.get("log_key"), rated.get(x.get("ref")))
                           for x in load_index(store, "errors", day_list)]
        if ref or f.only_thumbs_down:
            seen = {r["ref"] for r in index_rows}
            index_rows += [_row({**x, "outcome": "ok"}, x.get("log_key"), x) | {"failed": False}
                           for x in rated.values() if x.get("ref") not in seen]
        if ref:
            hits = [r for r in index_rows if r["ref"].lower() == ref]
            if hits:
                return [_full_row(store, hits[0], rated)], note
        else:
            rows = [r for r in index_rows if _keep(r, f)]
            return sorted(rows, key=lambda r: r["time"], reverse=True), note

    # Otherwise read the session files of those days (one user only when a user is chosen).
    keys = _session_keys(store, day_list, f.user)
    if len(keys) > MAX_FILES:
        note = f"Only the newest {MAX_FILES} of {len(keys)} sessions were searched: narrow the dates or pick a user."
        keys = sorted(keys, reverse=True)[:MAX_FILES]
    rows = []
    for key in keys:
        for rec in _jsonl(store.read(key)):
            row = _row(rec, key, rated.get(rec.get("request_id")))
            if ref:
                if row["ref"].lower() == ref:
                    return [row], note
                continue
            if _keep(row, f):
                rows.append(row)
    if ref:
        return [], note or "No question with this Ref in these days. Widen the dates."
    return sorted(rows, key=lambda r: r["time"], reverse=True), note


def _full_row(store, row, rated):
    """An index row, completed from its session log when that log can be read."""
    rec = get_record(store, row.get("log_key"), row["ref"])
    return _row(rec, row["log_key"], rated.get(row["ref"])) if rec else row


# ============================================================ one question's full log
def get_record(store, log_key, ref):
    if not log_key:
        return None
    try:
        text = store.read(log_key)
    except Exception:
        return None
    for rec in _jsonl(text):
        if rec.get("request_id") == ref:
            return rec
    return None


def session_records(store, log_key):
    try:
        return _jsonl(store.read(log_key)) if log_key else []
    except Exception:
        return []


def readable(rec):
    """The same text as the server's .txt logs."""
    try:
        return session_logger.render_text(rec)
    except Exception:
        return json.dumps(rec, indent=2, ensure_ascii=False, default=str)


def access_prefix(store):
    """Where the "who opened which log" records go. Outside copilot-logs/ on purpose: the logs are deleted after
    40 days, the access history is kept longer (its own S3 rule). copilot-logs/demo/ -> copilot-access/demo/."""
    p = store.prefix
    return "copilot-access/" + p[len("copilot-logs/"):] if p.startswith("copilot-logs/") else f"{p}access/"


def record_view(store, who, what):
    """Writes who opened which log, and when (Privacy level 1: every view is recorded). Never raises."""
    now = datetime.now().astimezone()
    entry = {"time": now.isoformat(timespec="seconds"), "who": who, **what}
    key = f"{access_prefix(store)}{now:%Y-%m-%d}/{now:%H%M%S}_{uuid.uuid4().hex[:8]}.json"
    try:
        store.write(key, json.dumps(entry, ensure_ascii=False, default=str))
        return True
    except Exception:
        return False


def access_history(store, day_list, who="", user=""):
    """Every recorded log view on these days, newest first. who: part of the developer's login; user: exact id."""
    rows = []
    for d in day_list:
        for key in store.list_keys(f"{access_prefix(store)}{d.isoformat()}/"):
            try:
                e = json.loads(store.read(key))
            except Exception:
                continue
            row = {"time": str(e.get("time") or "")[:19].replace("T", " "), "developer": e.get("who") or "",
                   "user": e.get("user") or "", "ref": e.get("ref") or "",
                   "whole_session": bool(e.get("whole_session")), "log_key": e.get("log_key") or ""}
            if who and who.lower() not in row["developer"].lower():
                continue
            if user and row["user"] != user:
                continue
            rows.append(row)
    return sorted(rows, key=lambda r: r["time"], reverse=True)
