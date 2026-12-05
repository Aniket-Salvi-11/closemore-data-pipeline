# Documents (RAG)

**What it does:** two kinds of PDFs. *Website documents*: the website stores the PDF in its own S3 and calls
`POST /internal/index`; Cleo cuts it into passages, embeds them locally (all-MiniLM-L6-v2, 384 dims) and stores them
in S3 Vectors with the region. *Deal documents*: uploaded through Cleo's deal API, stored in
`DEAL_DOCS_BUCKET`/`DEAL_DOCS_PREFIX`, with a padlock. A document question searches only what the user may see,
drops far-away passages, and the base model answers only from what is left, with file and page sources.

## Files (in `backend/`)
| File | Part |
|---|---|
| `website_connector.py` | `POST /internal/index`, `POST /internal/remove` (the main developer's file) |
| `copilot_docs.py` | indexing worker, `search()` (region filter + DB re-check), `deal_router` (deal documents, view link, padlock, delete), `set_focus` (deal first), `cleanup_deleted_deals` |
| `pdf_chunker.py` | the chunker (skips repeated headers/footers, keeps section titles) |
| `server.py` | `run_rag_retrieval`, `_sources_from`, `_cited_sources`, `_rag_sources` (frozen/tagged), `_retrieve`, `_document_part`, `_fallback_to_documents`, `_named_deal_ids`; includes `deal_router` unless `DEAL_DOCUMENTS=off` |
| `rag_answer.py` | `run_rag_answer`, `_is_weak`, spelling help, judge mode |
| `resources.py` | the embedding model and the S3 Vectors client |
| `../db/prod_migration.sql` section 5 | deal document columns and rules |

## Settings
`config.py`: `RAG_MODE`, `RAG_STRONG_DISTANCE`, `RAG_MAX_DISTANCE`, `RAG_JUDGE_URL`, `RAG_JUDGE_ON_ERROR`, `TOP_K`,
`SPELL_FIX_ENABLED`. `copilot_docs.py`: `DEAL_DOCS_BUCKET` (`dev-closemore`), `DEAL_DOCS_PREFIX`
(`copilot-docs/prod/deals/`), `DEAL_DOCUMENTS` (on), `DEAL_CLEANUP_MINUTES` (20), `MAX_BYTES` (20 MB),
`DOCUMENT_UPLOADS` (off on the website: Cleo's own general upload screen).

## Rules
- Search only through `docs.search()`; never `query_vectors` directly. Hits are re-checked in the database.
- A locked deal document: only people who can see the deal. Unlocked: the deal's region, never naming the deal.
  A hidden thing answers 404.
- Logs never go inside a documents folder. On a laptop set `DEAL_DOCS_PREFIX=copilot-docs/dev/deals/`.

## Test
`python test_deal_documents_api.py` (41, needs the test PostgreSQL after `db/test_prod_migration.py`),
`python copilot_selftest.py --deal-docs-write-test` (real S3, on the server). Live document search was tested in
the testing system (78/78).
