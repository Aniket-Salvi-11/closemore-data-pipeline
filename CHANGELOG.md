# CHANGELOG.md

Newest first. One line per change that another area should know about. Add your line in the same commit as the
change. Tag the area(s): [routing] [sql] [documents] [security] [tests] [frontend] [integration] [all].

## 2026-12-05
- [all] server.py split into config, resources, llm_client, turn_state, people, dialog, sql_steps, rag_answer,
  answers, api_models (code moved unchanged; RBAC-frozen code and every per-user data read stay in server.py).
  Settings at run time: `config.override()`. Branch `refactor-cleanup-split`.
- [tests] The "every data read goes through RBAC" tests read all split files, not only server.py.
- [all] Cleanup: one-off scripts, the old Lambda pipeline, extra chunkers, reports and PDFs moved to `archive/`.
  `pdf_chunker.py` is the only chunker. `requirements.txt` gained `pdfplumber`.
- [documents] Deleting a deal deletes its documents (hidden at once, files/vectors/rows removed by
  `cleanup_deleted_deals` every `DEAL_CLEANUP_MINUTES`=20). Region spellings ("EAST" / "East") match in search.
- [documents][frontend] Deal documents: upload in the deal's row card, padlock (locked = deal people only),
  5-minute view link, deal-first search, orange deal tag in the Documents panel.
- [integration] Update 2 + 3 delivered (combined guide `UPDATE_2_AND_3_FOR_MAIN_DEVELOPER.md`).

## 2026-12-04
- [all] Up to 4 questions at once (`MAX_PARALLEL_QUESTIONS`), Stop button (`POST /stop`), BOTH runs SQL and
  documents in parallel (`PARALLEL_BOTH`).
- [sql] Each read-only transaction ends right after its query (idle-in-transaction timeouts).
- [all] Logs copied to S3 every 20 minutes, Ref code (`error_ref`) on failed answers, Log Viewer (local tool).

## 2026-12-03
- [frontend] Row detail card (click a table row).

## 2026-11-17
- [routing] Relevance check (off-topic / unclear), BOTH split into `sql_part` / `doc_part`. Cleo name, face, sizes.

## 2026-11-15
- [integration] Integration copy for the main developer (Update 1), production migration tested (97 checks).

## 2026-11-14
- [all] Testing system committed: full pipeline, demo website, 150 backend tests.
