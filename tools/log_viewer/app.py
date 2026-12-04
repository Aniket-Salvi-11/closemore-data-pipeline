"""
Cleo Log Viewer -- for developers only. Finds the exact log of a question: by date, user, Ref, errors, thumbs-down.

Run (from the repo folder, venv active):
    streamlit run tools/log_viewer/app.py
It opens http://localhost:8501 on THIS computer only. It reads the logs and changes nothing; the only thing it writes
is a short "who opened which log" record (access/ folder), so every view can be checked later.

AWS: it uses your own AWS login (the normal AWS settings / AWS_PROFILE). Give that login READ access to the
copilot-logs/ folder and WRITE access only to copilot-logs/.../access/ (see tools/log_viewer/README.md).
Settings come from .env: LOG_S3_BUCKET, LOG_S3_PREFIX, LOG_DIR (all can be changed in the sidebar).
"""

import io
import json
import os
import sys
from datetime import date, timedelta

import streamlit as st

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import log_store as ls  # noqa: E402

ROUTES = ["SQL", "RAG", "BOTH", "CHAT", "ERROR", "BLOCKED", "REPEAT", "STOPPED", "DELETED"]

st.set_page_config(page_title="Cleo Log Viewer", page_icon="🔎", layout="wide")
st.title("🔎 Cleo Log Viewer")
st.caption("Developers only. Every log you open is recorded (who, when, which log).")

# ---------------------------------------------------------------- where to read
with st.sidebar:
    st.header("Logs")
    default_source = "S3" if os.environ.get("LOG_S3_BUCKET") else "Local folder"
    source = st.radio("Source", ["S3", "Local folder"], index=0 if default_source == "S3" else 1)
    prefix = st.text_input("Folder (prefix)", os.environ.get("LOG_S3_PREFIX", "copilot-logs/demo/"),
                           help="copilot-logs/demo/ for the demo, copilot-logs/prod/ for production")
    if source == "S3":
        bucket = st.text_input("Bucket", os.environ.get("LOG_S3_BUCKET", ""))
    else:
        folder = st.text_input("Folder", os.environ.get("LOG_DIR", os.path.join(ls.ROOT, "logs")))


@st.cache_resource(show_spinner=False)
def _store(kind, where, prefix):
    return ls.S3Store(where, prefix) if kind == "S3" else ls.LocalStore(where, prefix)


if source == "S3" and not bucket:
    st.info("Enter the bucket in the sidebar (or set LOG_S3_BUCKET in .env).")
    st.stop()
try:
    store = _store(source, bucket if source == "S3" else folder, prefix)
    who = st.session_state.setdefault(f"who:{store.describe()}", store.who())
except Exception as e:
    st.error(f"Could not open the logs: {e.__class__.__name__}: {e}")
    st.stop()
st.sidebar.caption(f"Reading {store.describe()}")
st.sidebar.caption(f"You are: {who}")

today = date.today()


def _dates(picked):
    if isinstance(picked, (list, tuple)):
        return (picked[0], picked[-1]) if picked else (today, today)
    return picked, picked


def _csv(rows, cols):
    out = io.StringIO()
    out.write(",".join(cols) + "\n")
    for r in rows:
        out.write(",".join('"' + str(r.get(k) if r.get(k) is not None else "").replace('"', '""') + '"'
                           for k in cols) + "\n")
    return out.getvalue()


# ---------------------------------------------------------------- tab 1: search the logs
def search_tab():
    with st.form("filters"):
        c1, c2, c3 = st.columns([2, 2, 2])
        picked = c1.date_input("Dates", (today - timedelta(days=6), today), max_value=today, format="YYYY-MM-DD")
        ref = c2.text_input("Ref (from the user)", placeholder="e.g. 313a1f59")
        word = c3.text_input("Word in the question", placeholder="e.g. closed deals")
        c4, c5, c6, c7 = st.columns([2, 1, 1, 2])
        user = c4.text_input("User id", placeholder="everyone", help="Exact user id, e.g. seed-u-1")
        only_errors = c5.checkbox("Errors only")
        only_down = c6.checkbox("👎 only")
        routes = c7.multiselect("Route", ROUTES)
        submitted = st.form_submit_button("Search", type="primary")
    date_from, date_to = _dates(picked)

    if not submitted and "rows" not in st.session_state:
        with st.expander("Users with logs on these days"):
            try:
                st.write(", ".join(ls.users(store, ls.days(date_from, date_to))) or "none")
            except Exception as e:
                st.warning(f"Could not list users: {e}")
        return

    if submitted:
        f = ls.Filters(date_from=date_from, date_to=date_to, user=user.strip(), ref=ref.strip(),
                       only_errors=only_errors, only_thumbs_down=only_down, routes=routes, word=word.strip())
        with st.spinner("Searching..."):
            try:
                rows, note = ls.search(store, f)
            except Exception as e:
                st.error(f"Search failed: {e.__class__.__name__}: {e}")
                return
        st.session_state["rows"], st.session_state["note"] = rows, note

    rows, note = st.session_state.get("rows", []), st.session_state.get("note", "")
    if note:
        st.warning(note)
    st.subheader(f"{len(rows)} question(s)")
    if not rows:
        return

    table_cols = ["time", "user", "ref", "route", "outcome", "seconds", "rating", "question", "error"]
    st.dataframe([{k: r.get(k) for k in table_cols} for r in rows], width="stretch", hide_index=True)
    d1, d2 = st.columns(2)
    d1.download_button("Download list (CSV)", _csv(rows, table_cols + ["comment"]), "cleo_logs.csv", "text/csv")
    d2.download_button("Download list (JSON lines)", "\n".join(json.dumps(r, ensure_ascii=False) for r in rows),
                       "cleo_logs.jsonl", "application/json")

    # one question's full log
    st.divider()
    labels = [f"{r['time']} · {r['user']} · Ref {r['ref']} · {r['route']} · {r['question'][:70]}" for r in rows]
    choice = st.selectbox("Open the full log of", range(len(rows)), format_func=lambda i: labels[i])
    row = rows[choice]
    whole = st.checkbox("Show the whole chat session (every question before and after)")

    rec = ls.get_record(store, row["log_key"], row["ref"])
    if rec is None:
        st.warning("The full log of this question is not available (not uploaded yet, or deleted).")
        st.json(row)
        return

    seen = st.session_state.setdefault("viewed", set())
    view_id = (row["log_key"], row["ref"], whole)
    if view_id not in seen:
        ls.record_view(store, who, {"log_key": row["log_key"], "ref": row["ref"], "user": row["user"],
                                    "whole_session": whole})
        seen.add(view_id)

    if row.get("rating"):
        st.info(f"Feedback: {'👎' if row['rating'] == 'down' else '👍'}" +
                (f" — “{row['comment']}”" if row.get("comment") else ""))
    records = ls.session_records(store, row["log_key"]) if whole else [rec]
    text = "\n".join(ls.readable(r) for r in records)
    st.code(text, language=None)
    st.download_button("Download this log (text)", text, f"cleo_log_{row['ref']}.txt", "text/plain")


# ---------------------------------------------------------------- tab 2: who opened which log
def access_tab():
    st.caption(f"Every log opened in this viewer is recorded in {ls.access_prefix(store)}")
    with st.form("access"):
        c1, c2, c3 = st.columns(3)
        picked = c1.date_input("Dates", (today - timedelta(days=29), today), max_value=today,
                               format="YYYY-MM-DD", key="access_dates")
        dev = c2.text_input("Developer", placeholder="everyone", help="Part of the AWS login, e.g. aniket")
        user = c3.text_input("User whose logs were opened", placeholder="everyone")
        go = st.form_submit_button("Show access history", type="primary")
    if not go:
        return
    date_from, date_to = _dates(picked)
    with st.spinner("Reading..."):
        try:
            rows = ls.access_history(store, ls.days(date_from, date_to), who=dev.strip(), user=user.strip())
        except Exception as e:
            st.error(f"Could not read the access history: {e.__class__.__name__}: {e}")
            return
    st.subheader(f"{len(rows)} log view(s)")
    if not rows:
        return
    cols = ["time", "developer", "user", "ref", "whole_session", "log_key"]
    st.dataframe([{k: r.get(k) for k in cols} for r in rows], width="stretch", hide_index=True)
    st.download_button("Download (CSV)", _csv(rows, cols), "cleo_log_access.csv", "text/csv")


tab_search, tab_access = st.tabs(["Search logs", "Access history"])
with tab_search:
    search_tab()
with tab_access:
    access_tab()
