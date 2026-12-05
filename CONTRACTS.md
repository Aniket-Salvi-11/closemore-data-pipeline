# CONTRACTS.md: what the parts of Cleo promise each other

Read this before changing anything that another area uses. If you change a contract, update this file and add a
line to `CHANGELOG.md` in the same commit.

## 1. Rules that never change without the owner's explicit OK

All code paths below are in `backend/` unless they say otherwise. The website-facing part of this file is also
written up for the main developer in `docs/API_CONTRACT.md`; `backend/test_contract.py` locks it.

- **RBAC freeze.** These must stay in `server.py`, character for character: `ask()`, `orchestrate()`,
  `run_rag_retrieval()`, `_sources_from()`, `_cited_sources()`, `_check_sql()`, `get_readonly_connection()`,
  `get_lookup_connection()`, `_warm_entity_index()`, `AskResponse`, and every line tagged `# RBAC` or `# SOURCES`.
  `test_server.py` compares them with `rbac_baseline_functions.json` / `rbac_baseline_lines.txt`.
  `AskResponse` may only gain new optional fields.
- **Every data read goes through RBAC.** Per-user reads use `get_readonly_connection()` (row-level security as the
  asking user). Name lookups use `get_lookup_connection()`. Never `get_connection()`, `psycopg2.connect` or
  `s3vectors.query_vectors` directly. Document search goes only through `docs.search()`. Tests check all split files.
- **Only these functions read CRM data per user:** `_try_template`, `run_sql_agent`, `_candidate_profiles`,
  `_person_everything` (all in `server.py`). A new reader needs the owner's OK and a test update.
- **Shared database `closemore_next`:** never run setup scripts on it. The main developer applies
  `db/prod_migration.sql` (a copy first). Our tests use a throwaway PostgreSQL server (`db/test_prod_migration.py`).
- **Secrets:** only in `.env`, never in git, never printed. Only the AWS keys are required in `.env`; other settings
  have defaults in `config.py`.

## 2. HTTP API (called by the website backend, never by the browser)

Headers: `X-Copilot-Service-Key` + `X-Copilot-User-Id` (or a signed JWT, `WEBSITE_AUTH_MODE=jwt`), checked by
`website_connector.get_website_user()`. No valid user gives `401`. Every chat route also exists under `/v1`
(`/v1/ask`, `/v1/feedback`, `/v1/stop`, `/v1/question-deleted`); the website uses the `/v1` paths.

### `POST /ask`
Request (`api_models.AskRequest`):
```
{ "question": str, "history": [{role, content}] (optional), "session_id": str | null,
  "client_request_id": str | null   (id made by the browser; needed for POST /stop) }
```
Response (`server.AskResponse`, all fields after `answer` optional):
```
question, route (CHAT|SQL|RAG|BOTH|ERROR), answer, sql, sql_error,
table {columns, rows, truncated}, chart {...}, tables [{title, columns, rows, truncated}],
scope {label, role, role_label, regions, user_id, name}, sources [{n, document, page, doc_id, snippet}],
choices [{label, value}], choice_prompt, people [{letter, name, label}], people_more [...],
request_id, error_ref, elapsed_ms
```
Errors inside the pipeline are still HTTP 200 with `route = "ERROR"`, a friendly `answer` and `error_ref`.

### Other routes
| Route | Body / result |
|---|---|
| `POST /feedback` | `{request_id, rating: up|down|none, comment?, session_id?}`; only the asker of that answer |
| `POST /stop` | `{client_request_id}`; only the asker; the pipeline stops before its next model call |
| `POST /question-deleted` | `{client_request_id, question?, session_id?}`; logged only |
| `GET /health` | service up + both model servers answer |
| `GET /me` | who is asking (`copilot_rbac.py`). `/demo/users` answers 404 in production |
| `POST /internal/index`, `POST /internal/remove` | the website indexes / removes a PDF it stored in its own S3 (service key only; `website_connector.py`) |
| `POST /documents`, `GET /documents`, `GET/DELETE /documents/{id}` | Cleo's own general upload screen: OFF on the website (`DOCUMENT_UPLOADS=off`) |
| `GET /deals/by-name?name=` | the one visible deal with that name (404 none, 409 several) |
| `POST/GET /deals/{id}/documents` | deal documents (locked by default); also under `/v1`; off with `DEAL_DOCUMENTS=off` |
| `DELETE /deals/{id}/documents/{doc_id}` | delete a deal document (uploader, deal owner, region admin, system admin) |
| `GET /documents/{id}/view` | 5-minute presigned link, logged (deal documents only here) |
| `PATCH /documents/{id}/lock` | `{locked: bool}`; uploader, deal owner, region admin, system admin |

Status codes: 400 bad request, 401 no valid user, 403 not allowed, 404 not found or not visible (never confirm
that a hidden thing exists), 409 several matches / already indexed, 413 over 20 MB, 415 not a PDF.

## 3. Python interfaces between areas

| Producer | Interface | Used by |
|---|---|---|
| `understander.py` (via `dialog._understand`) | `Understanding`: route, related, question (standalone), names, safety, relevance, clarify, sql_part, doc_part | routing in `server._handle_question` |
| `server.run_sql_agent(question, sql_url=None, pinned=())` | `{"status": rows|empty|failed|blocked|not_found|ambiguous, "sql", "columns", "rows", "error", "calls", "runs"}` | pipeline, fallback |
| `website_connector.get_website_user(request)` | the asking user id for every route (service key or JWT) | `copilot_rbac.get_current_user` |
| `server.run_rag_retrieval(question, top_k)` | list of hits `{distance, metadata: {text, source_file, page, doc_id, region, deal_id, ...}}`, already filtered by RBAC | `rag_answer`, `_retrieve` |
| `copilot_docs.search(user, vector, k)` | the only vector search: region filter + database re-check | `run_rag_retrieval` |
| `copilot_docs.set_focus(fn)` | deal ids named in the question are searched first | `server._handle_answer` |
| `llm_client.generate_ex(url, prompt, max_new_tokens, purpose)` | text + token counts; raises `LLMError` (kind: unreachable|timeout|http|format) | every model call |
| `llm_client.check_stopped()` | raises `QuestionStopped` (a BaseException) when the user pressed Stop | before each model call |
| `copilot_rbac` | `get_current_user`, `set_request_user`, `request_user`, `connect_for_request`, `connect_for_lookup`, `check_sql`, `audit`, `scope_info`, `visible_sql` | server, copilot_docs |
| `session_logger` | `start`, `log_event`, `finish`, `add_listener`; one JSON-lines file per session | everything; `log_uploader` copies to S3 |

## 4. Settings

All in `config.py` (default there, `.env` overrides). To change one at run time in a test or lab tool use
`config.override("NAME", value)`: it sets the name in every split file (`config.CLEO_MODULES`). `test_server.py`'s
`patch(server, ...)` does this for you. Every setting is listed in `.env.example`; only the AWS keys and the
service / RBAC secrets are required.

## 5. Database objects Cleo relies on (schema `rbac`)

`cur_user`, `cur_role`, `cur_org`, `cur_regions` (valid only with the HMAC signature), `can_see_deal`,
`can_see_contact`, `same_org`, `can_see_document`, `can_upload_region`, `can_see_doc` (padlock + deleted deal),
`doc_create`, `doc_create_for_deal`, `doc_set_status`, `doc_delete`, `can_lock_doc`, `doc_set_lock`,
`deal_docs_orphaned`, `doc_purge_orphan`. All created by `db/prod_migration.sql` (removed by
`db/prod_rollback.sql`); policies apply to the Copilot's role only, the main app is unchanged.
