# Documents (RAG)

**What it does:** PDFs are cut into passages, embedded locally (all-MiniLM-L6-v2, 384 dims) and stored in S3
Vectors with region and deal metadata. A document question searches only what the user may see, drops far-away
passages, and the base model answers only from what is left, with file and page sources.

## Files
| File | Part |
|---|---|
| `copilot_docs.py` | all document routes (general + deal documents, view link, padlock), indexing worker, `search()` (region filter + DB re-check), `set_focus` (deal first), `cleanup_deleted_deals` |
| `pdf_chunker.py` | the one chunker (skips repeated headers/footers, keeps section titles) |
| `server.py` | `run_rag_retrieval`, `_sources_from`, `_cited_sources`, `_rag_sources` (all frozen/tagged), `_retrieve`, `_document_part`, `_fallback_to_documents`, `_named_deal_ids` |
| `rag_answer.py` | `run_rag_answer`, `_is_weak`, spelling help (`_fix_spelling`), judge mode (`_judge`, `_document_answer`) |
| `resources.py` | the embedding model and the S3 Vectors client (shared with copilot_docs) |
| `05_documents.sql`, `06_deal_documents.sql` | document table and rules in the demo DB (`run_phase3.py` applies both, in order) |

## Settings (config.py / copilot_docs.py)
`RAG_MODE` (levels | judge), `RAG_STRONG_DISTANCE`, `RAG_MAX_DISTANCE`, `RAG_JUDGE_URL`, `RAG_JUDGE_ON_ERROR`,
`TOP_K`, `SPELL_FIX_ENABLED`, `SPELL_FIX_CANDIDATES`; in copilot_docs: `DOCS_BUCKET`, `DOCS_PREFIX`, `DOCS_INDEX`
(`closemore-docs-demo`), `MAX_BYTES` (20 MB), `DEAL_CLEANUP_MINUTES`.

## Rules
- Search only through `docs.search()`; never `query_vectors` directly. Hits are re-checked in the database.
- A locked deal document is visible only to people who can see the deal; unlocked = the deal's region, never naming
  the deal. A hidden thing answers 404, never "forbidden".
- Logs must never go inside the documents folder (the indexer would read them).

## Test
`python test_deal_documents.py` (rules, demo DB), `python test_deal_documents.py --live` (real S3 + vectors),
`python run_phase3.py` (live), `python rag_lab.py "question"` (one question step by step),
`python rag_compare.py testset_stem_proposals.jsonl` (scores). Manual: checklist sections Documents, BOTH, F20-F31.
