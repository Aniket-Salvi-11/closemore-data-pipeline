# Security (RBAC), FROZEN

**What it does:** guarantees a user only ever sees their own data. Cleo signs who is asking (HMAC); PostgreSQL
row-level security for the role `copilot_app` returns only that person's rows. The AI cannot get around it.

**Changes here need the owner's explicit OK, a migration and new tests.** Read CONTRACTS.md section 1 first.

## Files
| File | Part |
|---|---|
| `copilot_rbac.py` | `get_current_user` (X-Demo-User in the demo), signed identity, `connect_for_request` / `connect_for_lookup`, `check_sql` (one plain SELECT on allowed tables), `audit`, `/me`, `/demo/users` |
| `server.py` | frozen functions and `# RBAC` / `# SOURCES` lines (see CONTRACTS.md) |
| `rbac_baseline_functions.json`, `rbac_baseline_lines.txt` | the saved copies the freeze tests compare with |
| `02_rbac_policies.sql`, `04_app_role.sql`, `05_documents.sql`, `06_deal_documents.sql` | demo rules and roles |
| `guardrails.py` | SQL and input rules (first line of defence; the database is the real one) |

## Who sees what
System admin: the whole company. Sales admin / Executive without region: the whole company; with regions: those
regions. Sales rep: their regions AND deals they own or are on the team of. Contacts follow deals. Documents:
region rule; deal documents: padlock rule. Always the user's own company, active users only.

## Test
`python test_server.py` (Part 1: freeze + "every read through RBAC" over all split files), `python run_phase1.py
--tests-only`, `python run_phase2.py`, `python run_rbac_review.py`, `python test_deal_documents.py`. All on
`closemore_demo`, never on `closemore_next`.
