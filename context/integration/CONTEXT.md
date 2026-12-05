# Integration (the main developer's website)

A separate, clean copy: `C:\Users\asus\closemore-copilot-integration`, branch `integration` (remotes: `origin` team
repo, `personal`). The website's backend proxies `/api/copilot/*` to Cleo with `X-Copilot-Service-Key` +
`X-Copilot-User-Id`; the widget is one script tag.

**Note:** the integration copy's `server.py` is NOT split (it is one file there). When porting a change from the
demo, find the same function by name in its `server.py`. For a port, a chat needs only `CONTRACTS.md` + the
integration `server.py` (+ the files the change touches).

## Rules
- Never copy `.env`, the Log Viewer (`tools/log_viewer`), demo screens, mock data or private PDFs into it.
- Never run setup on `closemore_next`. The migration (`db/prod_migration.sql`) is the main developer's step; it is
  tested on a throwaway PostgreSQL server with `crm_schema_only.sql`.
- `backend/website_connector.py` is the main developer's file: the AI side never changes it.
- Settings have production defaults in code; only AWS keys are required in `.env`.

## Key files there
`backend/` (AI service, `website_connector.py`, `copilot_selftest.py`), `frontend/` (widget), `db/prod_migration.sql`,
`db/test_prod_migration.py`, `docs/` (API contract, deal documents API, database handoff, secrets), 
`UPDATE_2_AND_3_FOR_MAIN_DEVELOPER.md`, `CLAUDE_CODE_SETUP_TASK.md`, `INTEGRATION_CHANGES.md`.

## Test there
`cd backend && python test_server.py` (164), `test_guardrails.py` (81), `test_phase4_parts.py` (12),
`test_contract.py`, `test_deal_documents_api.py` (41), `python db/test_prod_migration.py` (139, throwaway server),
`cd frontend && npx vitest run` (219).
