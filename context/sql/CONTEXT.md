# SQL path

**What it does:** answers CRM-data questions. Order: fixed templates (no model) -> name lookup to IDs -> the SQL model
writes SQL -> clean-up, guardrails, schema check, RBAC guard, EXPLAIN -> run as the asking user -> at most one fix /
repair / improve call -> table, chart and one short line of text.

## Files (in `backend/`)
| File | Part |
|---|---|
| `server.py` | `run_sql_agent`, `_try_template`, `_entity_facts`, `_candidate_profiles`, `_person_everything`, `_disambiguate`, `_check_sql` (frozen), `get_readonly_connection` (frozen) |
| `sql_steps.py` | `SQL_SYSTEM` prompt, generate / fix / improve prompts, `_prepare_sql`, `_explain`, `_execute`, `DatabaseUnavailable` |
| `sql_templates.py` | reviewed fixed SQL for common questions |
| `entity_lookup.py` | names -> IDs (exact, then pg_trgm + difflib), duplicates for "which one?" |
| `schema_check.py`, `schema_format.py`, `schema.json`, `build_schema.py` | schema checks, the compact schema text, regenerating schema.json |
| `helper.py` | `clean_sql`, `fix_sql_dialect`, `auto_quote_identifiers` |
| `answers.py`, `answer_text.py` | `synthesize_answer`: the text above a table (code-written or model-written + checked) |
| `result_view.py` | rows -> `table` (max 200 rows) and `chart` |
| `people.py` | "which one?" lists, private user columns, person key |

## Settings (config.py)
`SQL_RAG_URL`, `BRAIN_URL`, `FIX_WITH_BRAIN`, `SQL_MAX_TOKENS`, `SQL_STATEMENT_TIMEOUT_MS`, `ANSWER_MODEL_ROWS`,
`ANSWER_MODEL_COLS`, `SCHEMA_PATH`.

## Rules
- Only the 4 functions in CONTRACTS.md section 1 read per-user data, all with `get_readonly_connection()`.
- Every query: one plain SELECT on allowed tables (`rbac.check_sql`), read-only transaction ended right after.
- The model never sees a table the RBAC guard does not allow. IDs are hidden unless the question asks for them.
- New template: build and check it in the testing system first (`run_rbac_review.py` there checks every template
  as every persona), then port it here.

## Test
In `backend/`: `python test_server.py`, `python test_guardrails.py`. `db/test_prod_migration.py` checks the rules
the SQL runs under. Manual: Q&A checklist sections SQL and Spelling (Website rows).
