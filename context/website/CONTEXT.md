# Website side (what the main developer owns)

The website backend proxies `/api/copilot/ask`, `/feedback`, `/stop`, `/question-deleted` to Cleo's `/v1/...`
routes with `X-Copilot-Service-Key` + `X-Copilot-User-Id` (from its own login session). The widget is one script
tag in the logged-in layout.

## Files
| File | Part |
|---|---|
| `backend/website_connector.py` | **his file**: who is asking, `/internal/index`, `/internal/remove`. The AI side never changes it. |
| `backend/copilot_selftest.py` | checks settings, database, AWS, the AI service and the website proxy, with a fix per failure |
| `db/prod_migration.sql` | his step: run on a copy first, then on `closemore_next` (`docs/DATABASE_HANDOFF.md`) |
| `UPDATE_2_AND_3_FOR_MAIN_DEVELOPER.md` | the current upgrade guide (8 steps) |
| `CLAUDE_CODE_SETUP_TASK.md` | the task his Claude Code follows (asks before each change, never touches the shared DB) |
| `docs/` | API contract, integration guide, deal documents API, database handoff, secrets, widget guide |
| `.env.example` | every setting; only the AWS keys and the service/RBAC secrets are required |

## Rules
- Never put `.env`, the Log Viewer, demo screens, mock data or private PDFs into this copy.
- Never run setup on `closemore_next`; the migration is tested on a throwaway server (`db/test_prod_migration.py`).
- The `/ask` proxy must forward the whole body (`client_request_id` is needed for Stop).
- Every update gets: code + tests here, a guide for him, a line in `INTEGRATION_CHANGES.md` and `CHANGELOG.md`.

## Status (2026-12-05)
Update 2 + 3 delivered; he has not applied them yet. No website screen for deal documents yet (his choice).
