# Security (RBAC), FROZEN

**What it does:** guarantees a user only ever sees their own data. The website backend says who is asking
(service key + user id, or JWT, in `website_connector.py`); Cleo signs the user id (HMAC); PostgreSQL row-level
security for the role `copilot_app` returns only that person's rows. The AI cannot get around it.

**Changes here need the owner's explicit OK, a migration change and new tests.** Read CONTRACTS.md section 1 first.

## Files
| File | Part |
|---|---|
| `backend/copilot_rbac.py` | signed identity, `connect_for_request` / `connect_for_lookup`, `check_sql`, `audit`, `/me` |
| `backend/website_connector.py` | `get_website_user()`: service key + `X-Copilot-User-Id`, or JWT (main developer's file) |
| `backend/server.py` | frozen functions and `# RBAC` / `# SOURCES` lines (see CONTRACTS.md) |
| `backend/rbac_baseline_functions.json`, `rbac_baseline_lines.txt` | saved copies the freeze tests compare with |
| `db/prod_migration.sql`, `db/prod_rollback.sql` | roles, `rbac` schema, policies for the Copilot's role only, documents, deal documents |
| `backend/guardrails.py` | SQL and input rules (first line of defence; the database is the real one) |

## Who sees what
System admin: the whole company. Sales admin / Executive without region: the whole company; with regions: those
regions. Sales rep: their regions AND deals they own or are on the team of. Contacts follow deals. Documents:
region rule; deal documents: padlock rule. Always the user's own company, active users only.

## Test
`backend/test_server.py` (Part 1: freeze + "every read through RBAC" over all split files),
`db/test_prod_migration.py` (139: every role, forged identity, bypass, main app unchanged, rollback; a TEST server
only, run from `db/`). Never on `closemore_next`.
