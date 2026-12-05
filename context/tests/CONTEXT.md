# Tests

| Suite | Command (folder) | Needs | Last result |
|---|---|---|---|
| Pipeline (fakes) | `python test_server.py` (backend) | nothing | 164/164 |
| Guardrails | `python test_guardrails.py` (backend) | nothing | 81/81 |
| Understanding / answer text / memory | `python test_phase4_parts.py` (backend) | nothing | 12/12 |
| Website contract | `python test_contract.py` (backend) | PyJWT | 6 (5 without PyJWT) |
| Production migration | `python test_prod_migration.py` (db) | a throwaway PostgreSQL with the CloseMore schema | 139/139 |
| Deal documents API | `python test_deal_documents_api.py` (backend) | the same test server, after the migration test | 41/41 |
| Widget | `npx vitest run` (frontend) | node | 219/219 |
| Self-test | `python copilot_selftest.py --quick [--log-write-test] [--deal-docs-write-test] [--site URL]` | the real setup | all OK |
| Manual Q&A | `Cleo_QA_Test_Checklist.xlsx`, Website rows | the dev website | - |

## How the tests work
- `test_stubs.py` replaces the database, AWS, the embedding model and RBAC with fakes, then imports `server`.
- `patch(server, name, value)` in test_server.py sets the name in every split file (`config.override`).
- Part 1 of test_server.py: the RBAC freeze reads `server.py`; the data-read checks read every file in
  `config.CLEO_MODULES`. Add a new split file to that list.
- `test_contract.py` locks the request/response fields and routes the website depends on.
