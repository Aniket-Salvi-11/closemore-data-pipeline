"""config.py -- Cleo's settings (split from server.py, unchanged).

Every setting has a default here; a line in .env overrides it. The logger `log` is set up here too.
To change a setting at run time (tests, rag_lab.py, rag_compare.py) use override(): after the split a setting such as
RAG_MODE is imported into several files, and changing only one of them would not reach the code in the others.
"""

import logging
import os
import sys

import db_connection  # noqa: F401  (loads .env before the settings below are read)
import session_logger

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s",
                    handlers=[h for h in (logging.StreamHandler(), session_logger.server_log_handler()) if h])


log = logging.getLogger("copilot")



SQL_RAG_URL = os.environ.get("SQL_RAG_URL", "https://ai.dev.closemore.in/ai/base/v1/chat/completions")
SQL_RAG_MODEL = os.environ.get("SQL_RAG_MODEL", "llama-base")

_brain_url_env = os.environ.get("BRAIN_URL")
BRAIN_URL = _brain_url_env or SQL_RAG_URL
BRAIN_MODEL = os.environ.get("BRAIN_MODEL") or (SQL_RAG_MODEL if not _brain_url_env else "llama-finetuned")
_MODEL_FOR_URL = {SQL_RAG_URL: SQL_RAG_MODEL, BRAIN_URL: BRAIN_MODEL}

FIX_WITH_BRAIN = os.environ.get("FIX_WITH_BRAIN", "0") == "1"

# Phase 4B: the "understander" first call (route + standalone question + names + safety flag in one JSON line)
UNDERSTAND_ENABLED = os.environ.get("UNDERSTAND_ENABLED", "1") == "1"
UNDERSTAND_URL = SQL_RAG_URL if os.environ.get("UNDERSTAND_ENDPOINT", "brain").lower() == "base" else BRAIN_URL
UNDERSTAND_MAX_TOKENS = int(os.environ.get("UNDERSTAND_MAX_TOKENS", "200"))
HISTORY_TURNS = int(os.environ.get("HISTORY_TURNS", "6"))
HISTORY_FULL_TURNS = int(os.environ.get("HISTORY_FULL_TURNS", "3"))   # newest turns as full lines, older ones short
# safety flag from the understander: block = a second, narrower check decides (its answer is final); log = only logged
GUARD_MODEL_ACTION = os.environ.get("GUARD_MODEL_ACTION", "block").lower()
# Phase 5A: one fallback per question -- SQL failed -> documents; documents found nothing -> SQL
FALLBACK_ENABLED = os.environ.get("FALLBACK_ENABLED", "1") == "1"
FALLBACK_ON_EMPTY = os.environ.get("FALLBACK_ON_EMPTY", "0") == "1"      # also when the SQL ran fine but found 0 rows
# spelling help for document questions: only when nothing passed the cutoff, words fixed against the nearest
# passages THIS user may see (the region-filtered search), then one more search
SPELL_FIX_ENABLED = os.environ.get("SPELL_FIX_ENABLED", "1") == "1"
SPELL_FIX_CANDIDATES = int(os.environ.get("SPELL_FIX_CANDIDATES", "10"))
FALLBACK_TO_DOCS_NOTE = "I couldn't answer this from the CRM records, so I searched the uploaded documents."
FALLBACK_TO_SQL_NOTE = "Nothing relevant was found in the documents, so I looked in the CRM records."
SAFETY_RECHECK_URL = BRAIN_URL if os.environ.get("SAFETY_RECHECK_ENDPOINT", "base").lower() == "brain" else SQL_RAG_URL

LLM_TIMEOUT_S = int(os.environ.get("LLM_TIMEOUT_S", "300"))             # waiting for the model's answer
LLM_CONNECT_TIMEOUT_S = int(os.environ.get("LLM_CONNECT_TIMEOUT_S", "10"))   # an unreachable server fails fast
CORS_ORIGINS = [o.strip() for o in os.environ.get("CORS_ORIGINS", "*").split(",") if o.strip()]

AWS_REGION = os.environ.get("AWS_REGION", "ap-south-1")
VECTOR_BUCKET = os.environ.get("VECTOR_BUCKET", "vector-s3-bucket")
INDEX_NAME = os.environ.get("INDEX_NAME", "closemore-docs")
EMBED_MODEL = "all-MiniLM-L6-v2"
TOP_K = 5

SCHEMA_PATH = os.environ.get("SCHEMA_PATH", "schema.json")
GENERATION_MAX_TOKENS = 512
SQL_MAX_TOKENS = int(os.environ.get("SQL_MAX_TOKENS", "300"))   # real queries are short; stops runaway output early
SQL_STATEMENT_TIMEOUT_MS = 30_000
CONTEXT_TOKENS = int(os.environ.get("LLM_CONTEXT_TOKENS", "8000"))   # per-request context of the llama.cpp servers (-c divided by slots)
CONTEXT_WARN_TOKENS = int(CONTEXT_TOKENS * 0.88)
ANSWER_MODEL_ROWS = int(os.environ.get("ANSWER_MODEL_ROWS", "10"))    # rows / columns the final-answer model may see
ANSWER_MODEL_COLS = int(os.environ.get("ANSWER_MODEL_COLS", "8"))
# Document chunks farther than this (cosine distance) are treated as "not relevant". From the logs: real hits were 0.39-0.56,
# unrelated ones 0.60-0.85. Tune it with the rag_retrieval events in the session logs.
# Two levels: distance <= RAG_STRONG_DISTANCE = relevant; up to RAG_MAX_DISTANCE = "weak match" (the model may use it only
# if it really answers the question); farther = dropped. MiniLM cosine distance; tune with real questions.
# RAG_MODE=levels (default): distance <= 0.58 relevant, up to 0.75 "weak match" (spelling help retries when nothing is
#   relevant), farther dropped; no judge.  RAG_MODE=judge: top chunks up to 0.85 -> base answer or NOT_IN_DOCUMENTS ->
#   the fine-tuned model judges YES/NO.
RAG_MODE = os.environ.get("RAG_MODE", "levels").strip().lower()
RAG_STRONG_DISTANCE = float(os.environ.get("RAG_STRONG_DISTANCE", "0.58"))
RAG_MAX_DISTANCE = float(os.environ.get("RAG_MAX_DISTANCE", "0.85" if RAG_MODE == "judge" else "0.75"))
RAG_JUDGE_URL = SQL_RAG_URL if os.environ.get("RAG_JUDGE_ENDPOINT", "brain").lower() == "base" else BRAIN_URL
RAG_JUDGE_ON_ERROR = os.environ.get("RAG_JUDGE_ON_ERROR", "accept").lower()   # judge unreachable/unclear: accept | reject
NOT_IN_DOCS = "NOT_IN_DOCUMENTS"



# BOTH questions: the document part (search + answer) runs in a background thread while the SQL part runs, instead of
# after it. PARALLEL_BOTH=0 = one after the other (as before).
PARALLEL_BOTH = os.environ.get("PARALLEL_BOTH", "1") == "1"


# ---- changing a setting at run time --------------------------------------------------------------------------------
# The files server.py was split into. Each imports the settings and functions it uses, so one name (e.g. RAG_MODE or
# generate_ex) can be bound in several of them.
CLEO_MODULES = ("server", "config", "resources", "llm_client", "turn_state", "people", "dialog", "sql_steps",
                "rag_answer", "answers", "api_models")


def override(name, value):
    """Set `name` to `value` in every Cleo file that has it (for tests and the RAG lab tools; the running server never
    calls this). Returns [(module, old value)], so the caller can put the old values back."""
    old = []
    for m in CLEO_MODULES:
        mod = sys.modules.get(m)
        if mod is not None and name in vars(mod):
            old.append((mod, vars(mod)[name]))
            setattr(mod, name, value)
    return old
