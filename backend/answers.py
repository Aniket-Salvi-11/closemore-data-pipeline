"""answers.py -- the text above a table, and rewriting follow-up questions (split from server.py, unchanged).

synthesize_answer: one short line written by code, or by the model and then checked against the real rows (no
invented names or numbers). _maybe_rewrite: turns "and his deals?" into a standalone question.
"""

import answer_text
import conversation as conv
import guardrails
import re
import session_logger

from config import ANSWER_MODEL_COLS, ANSWER_MODEL_ROWS, BRAIN_URL, GENERATION_MAX_TOKENS, log
from llm_client import generate, generate_ex
from people import _KIND_NOUNS
from turn_state import _turn_people


def _log_answer(source, problems=None, **extra):
    session_logger.log_event("answer_check", source=source, passed=not problems, problems=problems or [], **extra)
    session_logger.note(answer_source=source)


def _code_fallback(code_text, rag_answer):
    return code_text if rag_answer is None else f"{code_text}\n\n{rag_answer}"


def synthesize_answer(question, sql_result=None, rag_answer=None, table_shown=False):
    has_rows = bool(sql_result and sql_result.get("rows"))
    code_text = answer_text.build_summary(sql_result, table_shown, max_rows=guardrails.MAX_ROWS) if has_rows else None

    people = _turn_people.get()
    if has_rows and people and not sql_result.get("entity"):          # several chosen people: "Found 9 deals for 4 people"
        sql_result = dict(sql_result, entity=f"{len(people)} {_KIND_NOUNS.get(people[0].get('kind', 'user'), 'matches')}")
        code_text = answer_text.build_summary(sql_result, table_shown, max_rows=guardrails.MAX_ROWS)

    # 1) Known question shapes (templates): CODE writes the sentence. No model call, instant, cannot contradict the rows.
    if has_rows and rag_answer is None and answer_text.has_builder(sql_result.get("template")):
        _log_answer("code")
        return code_text
    # 1b) C3: any answer with a table, or about several chosen people: CODE writes the sentence too. The model never
    #     describes rows it only partly saw, so it cannot add a false sentence ("X is not recorded").
    if has_rows and rag_answer is None and (table_shown or people):
        _log_answer("code", reason="table" if table_shown else "several people")
        return code_text
    # 1c) BOTH with a table: the same rule for the CRM part. CODE writes the sentence about the rows, followed by the
    #     document answer unchanged (it is already grounded, with its sources). The model miscounted the rows here
    #     ("2 open deals" above a 3-row table). Without a table (e.g. a count), the model still links the two parts.
    if has_rows and rag_answer is not None and (table_shown or people) and code_text:
        _log_answer("code+documents", reason="table" if table_shown else "several people")
        return _code_fallback(code_text, rag_answer)

    # 2) Everything else: the model writes it from a SMALL slice of the rows, and the result is checked in code.
    context_parts = []
    if has_rows:
        head, table_str = answer_text.rows_for_model(sql_result["columns"], sql_result["rows"], max_rows=ANSWER_MODEL_ROWS,
                                                     max_cols=ANSWER_MODEL_COLS, show_ids=sql_result.get("show_ids", False))
        context_parts.append(f"[SQL Result -- {head}]\n{table_str}")
        if sql_result.get("scoped"):
            context_parts.append("[These rows are only the deals THIS user is allowed to see. When you give a count or total, "
                                 "say it is of the deals they can see, e.g. \"4 deals that you can see\".]")
        if sql_result.get("entity"):
            context_parts.append(f"[The rows were filtered to: {sql_result['entity']}]")
        elif sql_result.get("entities"):
            context_parts.append("[Names recognised in the question: " + ", ".join(sql_result["entities"]) + "]")
    if rag_answer is not None:
        context_parts.append(f"[Answer drawn from document search]\n{rag_answer}")

    context = "\n\n".join(context_parts) if context_parts else "(no data retrieved)"
    if has_rows and table_shown:
        table_note = ("The user already sees the full table under your answer, so never mention it. Write ONE or TWO short sentences: "
                      "the main finding, such as the highest, the lowest, or how many there are. Do NOT list or repeat the rows.\n")
    elif has_rows:
        table_note = "Answer in one short sentence.\n"
    else:
        table_note = ""
    cites = answer_text.cited_sources(rag_answer)
    source_note = ("The document answer cites its documents as (Source N). Keep every (Source N) reference exactly as written, "
                   "right after the fact it supports. Do not renumber, add or remove source numbers.\n" if cites else "")
    # BOTH: answer both parts and connect them where the context really links them (the same deal, person or company)
    both_note = ("The question has a CRM part and a document part: answer both. Where the document information is about the "
                 "same deal, person or company as the rows, connect them in one sentence. Never invent a link the context "
                 "does not show.\n" if (has_rows and rag_answer is not None) else "")
    prompt = f"""Answer the question using ONLY the context below.

If context includes an SQL Result, that is an authoritative structured fact from the live database.
If context includes an "Answer drawn from document search", that was already grounded in source
documents by a separate step -- synthesize it into your final answer, but if it says information
wasn't found, don't invent something instead.

Do NOT perform any arithmetic, summing, or multi-step calculations yourself. If the question requires
combining multiple numeric figures, state each figure separately with its source instead.

If the context doesn't contain enough information to answer, say so clearly instead of guessing.
If rows are present they DO answer the question; the person's name may not be a column when the rows were filtered to that person.
Use the column headings to decide what each value is (a contact's name is not the deal owner's name).

Write the answer directly to a CRM user. Never mention "SQL", "queries", "context" or other internal steps.
If a value shows "(empty)", say it is not recorded.
{table_note}{source_note}{both_note}
Context:
{context}

Question: {question}

Answer:"""
    try:
        text, info = generate_ex(BRAIN_URL, prompt, max_new_tokens=(220 if (has_rows and table_shown) else GENERATION_MAX_TOKENS),
                                 purpose="final_answer")
    except Exception as e:
        if code_text is None and rag_answer is None:
            raise
        log.warning(f"final-answer model call failed ({str(e)[:200]}); using the code-written answer")
        _log_answer("code", ["model_call_failed"], error=str(e)[:200])
        return _code_fallback(code_text, rag_answer) if code_text else rag_answer

    text = answer_text.clean_model_answer(text)            # removes prompt echoes ("Here's the main finding:", "...shown separately")
    problems = answer_text.check(text, question, sql_result if has_rows else None, table_shown,
                                 cut_off=info["cut_off"], allowed_text=rag_answer or "")
    problems += answer_text.source_problems(text, rag_answer)   # the (Source N) chips must match the text
    if not problems:
        _log_answer("model")
        return text
    log.warning(f"answer check failed {problems}: {text[:150]!r}")
    if code_text is not None:
        _log_answer("code", problems, rejected=text[:200])
        return _code_fallback(code_text, rag_answer)
    if rag_answer is not None:
        _log_answer("document_answer", problems, rejected=text[:200])
        return rag_answer
    _log_answer("model", problems)
    return text



_ID_REQUEST = re.compile(r"(?<![A-Za-z0-9])ids?\b|\b(?:identifiers?|uuids?)\b", re.I)


def _wants_ids(question):
    """Internal IDs (Deal_ID, Owner_ID ...) stay hidden unless the person asks for them."""
    return bool(_ID_REQUEST.search(question or ""))


def _maybe_rewrite(turns, question):
    """Follow-up questions are rewritten into standalone questions by the fine-tuned model. Returns (question, changed)."""
    if not turns or not conv.looks_like_followup(question):
        return question, False
    try:
        raw = generate(BRAIN_URL, conv.build_rewrite_prompt(turns, question), max_new_tokens=80, purpose="rewrite")
    except Exception as e:
        log.warning(f"follow-up rewrite failed ({e}); using the question as typed")
        return question, False
    new_q, changed = conv.parse_rewrite(raw, question)
    session_logger.log_event("rewrite", original=question, rewritten=new_q, changed=changed)
    if changed:
        log.info(f"Rewrote follow-up: {question!r} -> {new_q!r}")
    return new_q, changed
