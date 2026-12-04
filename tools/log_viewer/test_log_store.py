"""Tests for the Log Viewer's search (no AWS: a local logs folder and a fake S3).  Run:  python tools/log_viewer/test_log_store.py"""
import json
import os
import sys
import tempfile
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import log_store as ls  # noqa: E402

D = date(2026, 12, 4)


def _rec(ref, user, q, route="SQL", outcome="ok", offered=False, error=None, t="2026-12-04T10:00:00+05:30"):
    events = [{"t_ms": 0, "kind": "rbac_user", "user_id": user}]
    if error:
        events.append({"t_ms": 5, "kind": "error", "error": error})
    return {"time": t, "session_id": "s", "request_id": ref, "question": q, "history_turns": 0, "route": route,
            "outcome": outcome, "total_ms": 4200, "answer": "a", "sql": None, "sql_error": None, "user_id": user,
            "role": "Sales_Rep", "offered_retry": offered, "events": events}


def _folder():
    d = tempfile.mkdtemp()
    w = lambda name, lines: open(os.path.join(d, name), "w", encoding="utf-8").write(
        "".join(json.dumps(x) + "\n" for x in lines))
    w("session_20261204-100000_aaaa1111.jsonl", [_rec("r1", "u-1", "show my deals"),
                                                 _rec("r2", "u-1", "closed deals each month", route="ERROR",
                                                      outcome="system_error", error="llm timeout",
                                                      t="2026-12-04T10:05:00+05:30")])
    w("session_20261204-110000_bbbb2222.jsonl", [_rec("r3", "u-2", "contacts in Pune", t="2026-12-04T11:00:00+05:30")])
    w("session_20261203-090000_cccc3333.jsonl", [_rec("r9", "u-2", "yesterday question", t="2026-12-03T09:00:00+05:30")])
    store = ls.LocalStore(d, "copilot-logs/demo/")
    os.environ["LOG_HOST"] = "srv1"
    key1 = "copilot-logs/demo/2026/12/04/user=u-1/session_20261204-100000_aaaa1111.jsonl"
    w("index_errors_20261204.jsonl", [{"ref": "r2", "time": "2026-12-04T10:05:00+05:30", "user_id": "u-1",
                                       "question": "closed deals each month", "route": "ERROR",
                                       "outcome": "system_error", "error": "llm timeout", "log_key": key1}])
    w("index_feedback_20261204.jsonl", [
        {"ref": "r1", "time": "2026-12-04T10:01:00", "rating": "up", "user_id": "u-1", "question": "show my deals",
         "route": "SQL", "log_key": key1},
        {"ref": "r1", "time": "2026-12-04T10:02:00", "rating": "down", "comment": "wrong owner", "user_id": "u-1",
         "question": "show my deals", "route": "SQL", "log_key": key1}])
    return store


def F(**kw):
    return ls.Filters(date_from=kw.pop("date_from", D), date_to=kw.pop("date_to", D), **kw)


def test_users_of_a_day_come_from_the_folders():
    store = _folder()
    assert ls.users(store, [D]) == ["u-1", "u-2"]


def test_a_user_on_a_day():
    rows, _ = ls.search(_folder(), F(user="u-1"))
    assert [r["ref"] for r in rows] == ["r2", "r1"]                 # newest first
    assert rows[1]["rating"] == "down" and rows[1]["comment"] == "wrong owner"   # latest rating wins


def test_errors_only_uses_the_index():
    rows, _ = ls.search(_folder(), F(only_errors=True))
    assert [r["ref"] for r in rows] == ["r2"] and rows[0]["error"] == "llm timeout"


def test_thumbs_down_only():
    rows, _ = ls.search(_folder(), F(only_thumbs_down=True))
    assert [r["ref"] for r in rows] == ["r1"]


def test_ref_finds_the_exact_question_with_its_full_log():
    store = _folder()
    rows, _ = ls.search(store, F(ref="R2"))                          # any case
    assert len(rows) == 1 and rows[0]["question"] == "closed deals each month"
    rec = ls.get_record(store, rows[0]["log_key"], "r2")
    text = ls.readable(rec)
    assert "QUESTION: closed deals each month" in text and "llm timeout" in text
    rows, _ = ls.search(store, F(ref="r3"))                          # not in an index: found in the session files
    assert rows and rows[0]["user"] == "u-2"
    rows, note = ls.search(store, F(ref="zzzz"))
    assert rows == [] and "No question" in note


def test_word_route_and_dates():
    store = _folder()
    assert [r["ref"] for r in ls.search(store, F(word="PUNE"))[0]] == ["r3"]
    assert [r["ref"] for r in ls.search(store, F(routes=["ERROR"]))[0]] == ["r2"]
    rows, _ = ls.search(store, F(date_from=date(2026, 12, 3)))
    assert {r["ref"] for r in rows} == {"r1", "r2", "r3", "r9"}


def test_every_opened_log_is_recorded_and_shown_in_access_history():
    store = _folder()
    assert ls.record_view(store, "local:dev", {"ref": "r2", "user": "u-1", "log_key": "k", "whole_session": True})
    assert ls.record_view(store, "arn:aws:iam::1:user/other", {"ref": "r3", "user": "u-2", "log_key": "k2"})
    today = [date.today()]
    rows = ls.access_history(store, today)
    assert {r["ref"] for r in rows} == {"r2", "r3"} and all(r["time"] for r in rows)
    assert [r["ref"] for r in ls.access_history(store, today, who="DEV")] == ["r2"]       # part of the login, any case
    assert [r["ref"] for r in ls.access_history(store, today, user="u-2")] == ["r3"]
    assert ls.access_history(store, today, who="dev")[0]["whole_session"] is True
    assert ls.search(store, F())[0]                                                      # access files are not logs


class _FakeS3:
    """Enough of boto3's S3 client for S3Store."""

    def __init__(self, files):
        self.files = dict(files)

    def get_paginator(self, _name):
        files = self.files

        class P:
            def paginate(self, Bucket, Prefix):
                yield {"Contents": [{"Key": k} for k in sorted(files) if k.startswith(Prefix)]}
        return P()

    def get_object(self, Bucket, Key):
        import io
        return {"Body": io.BytesIO(self.files[Key].encode())}

    def put_object(self, Bucket, Key, Body, **kw):
        self.files[Key] = Body.decode()


def test_s3_store_reads_the_same_layout():
    p = "copilot-logs/prod/"
    fake = _FakeS3({
        f"{p}2026/12/04/user=u-7/session_20261204-120000_dddd4444.jsonl": json.dumps(_rec("r7", "u-7", "hi")) + "\n",
        f"{p}index/errors/2026-12-04/srv1.jsonl": "",
    })
    store = ls.S3Store("bucket", p, client=fake)
    rows, _ = ls.search(store, F(user="u-7"))
    assert [r["ref"] for r in rows] == ["r7"]
    ls.record_view(store, "arn:dev", {"ref": "r7"})
    assert any(k.startswith("copilot-access/prod/") for k in fake.files)      # outside copilot-logs/ (kept longer)
    assert [r["ref"] for r in ls.access_history(store, [date.today()])] == ["r7"]


if __name__ == "__main__":
    fns = [v for k, v in globals().items() if k.startswith("test_") and callable(v)]
    failed = 0
    for fn in fns:
        try:
            fn(); print("ok  ", fn.__name__)
        except Exception as e:
            import traceback; failed += 1; print("FAIL", fn.__name__, "->", repr(e)); traceback.print_exc(limit=4)
    print(f"\n{len(fns) - failed}/{len(fns)} passed")
