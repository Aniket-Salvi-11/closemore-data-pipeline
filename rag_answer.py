"""rag_answer.py -- answering from documents (split from server.py, unchanged).

The base model's answer from the retrieved passages, "weak match" levels, spelling help for misspelled names, and the
judge (judge mode). The search itself (run_rag_retrieval, region-filtered and re-checked in the database) and the
source chips (_sources_from, _cited_sources) are RBAC/SOURCES code and stay in server.py.
"""

import conversation as conv
import copilot_docs as docs
import copilot_rbac as rbac
import difflib
import re
import session_logger

from config import NOT_IN_DOCS, RAG_JUDGE_ON_ERROR, RAG_JUDGE_URL, RAG_MODE, RAG_STRONG_DISTANCE, SPELL_FIX_CANDIDATES, SQL_RAG_URL, log
from llm_client import LLMError, generate
from resources import embed_model


def _display_name(source):
    """AI/1777114575352-DRAFT_STEM--TATA-Proposal_V3 (1).pdf -> DRAFT STEM - TATA-Proposal V3"""
    name = str(source or "document").replace("\\", "/").split("/")[-1]
    name = re.sub(r"\.pdf$", "", name, flags=re.I)
    name = re.sub(r"^\d{8,}[-_ ]+", "", name)
    name = re.sub(r"\s*\(\d+\)$", "", name)
    name = name.replace("--", " - ").replace("_", " ")
    return re.sub(r"\s+", " ", name).strip() or "document"



def run_rag_answer(question, chunks):
    if not chunks:
        return conv.NO_DOCS_MSG
    context_blocks = []
    for i, hit in enumerate(chunks, start=1):
        meta = hit.get("metadata", {})
        weak = " -- weak match" if _is_weak(hit) else ""
        context_blocks.append(f"[Source {i}: {_display_name(meta.get('source_file'))}, page {meta.get('page')}{weak}]\n{meta.get('text', '')}")
    context = "\n\n".join(context_blocks)
    weak_note = ("Blocks marked \"weak match\" may not be about the question: use them ONLY if they clearly answer it. "
                 "If no block answers the question, say that the uploaded documents do not cover it.\n\n"
                 if any(_is_weak(h) for h in chunks) else "")
    if RAG_MODE == "judge":
        weak_note = (f"The context may not be about the question at all. If it does not contain the answer, reply with exactly "
                     f"{NOT_IN_DOCS} and nothing else.\n\n")
    prompt = f"""Answer the question using ONLY the context below. Each [Source N] block may come from a DIFFERENT document -- do not merge facts across different source documents as if they describe one thing.

Cite every fact: put (Source N) right after the sentence it comes from, using the number of its [Source N] block, for example "Payment is due in 30 days (Source 2)." Never invent a source number.
Write short paragraphs, one topic each, separated by a blank line. No headings.

Do NOT perform any arithmetic or multi-step calculations -- state figures separately with their source instead.

If the context doesn't contain enough information to answer, say so clearly.
{weak_note}
Context:
{context}

Question: {question}

Answer:"""
    return generate(SQL_RAG_URL, prompt, purpose="rag_answer")



_SPELL_SKIP = set("""what which who whom whose when where why how does do did is are was were the and for with from that this these
those their there about into than then them they have has had can could would should will your yours ours mine also please tell show
give list find any some each every more most less much many""".split())


def _spelling_candidates(question):
    """Words of the passages nearest to the question that THIS user may see (same RBAC-filtered search as RAG)."""
    q_vector = embed_model.encode([question], normalize_embeddings=True)[0].tolist()
    words = set()
    for hit in docs.search(rbac.request_user(), q_vector, SPELL_FIX_CANDIDATES):
        words.update(re.findall(r"[a-z][a-z0-9]{2,}", str((hit.get("metadata") or {}).get("text") or "").lower()))
    return words


def _fix_spelling(question, vocabulary):
    """Replaces words that are not in the vocabulary by a close vocabulary word ("pren" -> "prem").
    Returns (corrected question, [(typed, fixed), ...])."""
    if not vocabulary:
        return question, []
    fixes = []

    def fix(m):
        word = m.group(0)
        low = word.lower()
        if len(low) < 4 or low in vocabulary or low in _SPELL_SKIP or low.isdigit():
            return word
        close = difflib.get_close_matches(low, vocabulary, n=1, cutoff=0.75)
        if not close or close[0] == low:
            return word
        fixes.append((word, close[0]))
        return close[0]
    return re.sub(r"[A-Za-z][A-Za-z0-9]*", fix, question), fixes


def _is_weak(hit):
    if RAG_MODE == "judge":                     # judge mode: no distance labels, the judge decides
        return False
    d = hit.get("distance")
    return d is not None and d > RAG_STRONG_DISTANCE



_JUDGE_PROMPT = """You check an answer that was written from document passages.

Question: {question}

Passages:
{passages}

Answer: {answer}

Does the answer really answer the question, using only facts from the passages? Reply with exactly one word: YES or NO.
Reply:"""


def _judge(question, chunks, answer):
    """The fine-tuned model's one-word verdict. Returns yes | no | unclear."""
    passages = "\n".join(f"[{i}] " + " ".join(str((h.get("metadata") or {}).get("text") or "").split())[:500]
                          for i, h in enumerate(chunks, 1))
    try:
        raw = generate(RAG_JUDGE_URL, _JUDGE_PROMPT.format(question=question, passages=passages, answer=answer[:1500]),
                       max_new_tokens=3, purpose="rag_judge")
    except LLMError as e:
        session_logger.log_event("rag_judge", verdict="unclear", error_kind=e.kind)
        return "unclear"
    m = re.match(r"^\W*(YES|NO)\b", str(raw).strip().upper())
    verdict = m.group(1).lower() if m else "unclear"
    session_logger.log_event("rag_judge", verdict=verdict, raw=str(raw)[:40])
    return verdict


def _document_answer(question, chunks):
    """Answer from the chunks, or (None, reason) when the documents do not answer the question.
    levels mode: as before (the model's answer is always used)."""
    if not chunks:
        return None, "no_chunks"
    answer = run_rag_answer(question, chunks)
    if RAG_MODE != "judge":
        return answer, "ok"
    if NOT_IN_DOCS in str(answer).upper().replace(" ", "_") or not str(answer).strip():
        session_logger.log_event("rag_answer", result="not_in_documents", chunks=len(chunks))
        log.info("RAG: the base model says the passages do not answer the question")
        return None, "not_in_documents"
    verdict = _judge(question, chunks, answer)
    if verdict == "yes" or (verdict == "unclear" and RAG_JUDGE_ON_ERROR != "reject"):
        return answer, f"judge_{verdict}"
    log.info(f"RAG: judge said {verdict.upper()} -- answer not used")
    return None, f"judge_{verdict}"
