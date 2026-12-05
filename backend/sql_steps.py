"""sql_steps.py -- the parts of the SQL route that do not read data (split from server.py, unchanged).

The SQL prompt (SQL_SYSTEM) and the generate / fix / improve prompts, SQL clean-up, EXPLAIN and execute on a
connection the caller passes in, and DatabaseUnavailable.
run_sql_agent, _try_template and _check_sql stay in server.py: they open the per-user (row-level security) connection
and are part of the RBAC code.
"""

import psycopg2.errors
import re
from helper import auto_quote_identifiers, clean_sql, fix_sql_dialect

from resources import schema_dict, schema_str


SQL_SYSTEM = f"""You are a PostgreSQL Text-to-SQL system. Output ONLY PostgreSQL -- never SQLite or MySQL.

SCHEMA (one line per table: name(column type, ...); "links" show how tables connect; example values are samples
from the current data, not a complete list):
{schema_str}

RULES:
1. Use ONLY tables/columns from SCHEMA. Never invent identifiers or JOINs.
2. Double-quote every table and column: "deals"."Deal_Value", d."Deal_Value"
3. Text match (partial/case-insensitive) -> ILIKE '%value%'
4. String aggregation -> STRING_AGG(col, ', '), never GROUP_CONCAT
5. NULL handling -> COALESCE(...), never IFNULL
6. GROUP BY every selected non-aggregated column.
7. Select only the columns needed to answer the question.
8. Return all matching rows unless a specific number is requested.
9. Columns such as Owner_ID, Assigned_To, Assigned_By, Created_By hold USER IDs. When the question asks WHO or WHICH
   owner/person, JOIN "users" ON "users"."User_ID" = <that column> and return "First_Name" and "Last_Name" instead of the raw ID.
10. Deal_Type, Sale_Type and Region are categories, NOT product or company names. Product names live in "products"."Name"
    (reach them via "deals" -> "line_items" -> "products"); contact and company names live in "contacts" (via "deals"."Associated_Contact_ID").
11. Do NOT add filters (Status, Current_Stage, Deal_Type, Region, ...) unless the question names a value for them.
    Never use placeholder values such as '%value%'.
12. Every alias you use (for example u."First_Name") must be defined in FROM/JOIN first, e.g. JOIN "users" u ON ...
    Once an alias is defined, use the alias and not the table name.
13. Numeric columns (Deal_Value, ARR, TCV, ...) are never cast to dates. For date logic use "Created_At" or "Expected_Close_Date"::date.
14. A person's full name is stored in TWO columns, First_Name and Last_Name. Never search a whole name in one column.
    When RESOLVED ENTITIES are listed in the task, use those exact IDs instead of searching by name.
15. "Working on" a person means the deals they own: "deals"."Owner_ID" = that person's "users"."User_ID".

DATES -- POSTGRESQL ONLY:
- Date columns may be stored as TEXT or DATE; "col"::date is always safe.
- Use CURRENT_DATE, DATE_TRUNC('month'/'quarter'/'year', CURRENT_DATE), and INTERVAL '1 month' / '3 months' etc.
- FORBIDDEN: DATE('now', ...), strftime(), julianday(), SQLite date modifiers.
"""


def _facts_block(facts):
    return f"\nRESOLVED ENTITIES (exact IDs found in the database; use them, do not search by name):\n{facts}\n" if facts else ""


def _generate_prompt(question, facts=""):
    return f"""{SQL_SYSTEM}
TASK: Write ONE SQL query that answers the QUESTION.

QUESTION:
{question}
{_facts_block(facts)}
Output ONLY the SQL query, no explanation or markdown.

SQL:
"""


def _fix_prompt(question, sql, problems, facts=""):
    bullets = "\n".join(f"- {p}" for p in problems)
    return f"""{SQL_SYSTEM}
TASK: The PREVIOUS SQL has problems. Rewrite it so that it is correct and still answers the QUESTION.

QUESTION:
{question}
{_facts_block(facts)}
PREVIOUS SQL:
{sql}

PROBLEMS FOUND:
{bullets}

Fix every problem listed. Use ONLY tables/columns from SCHEMA. Output ONLY the corrected SQL query, no explanation.

SQL:
"""


def _improve_prompt(question, sql, facts=""):
    return f"""{SQL_SYSTEM}
TASK: The PREVIOUS SQL ran without errors but returned ZERO rows.

QUESTION:
{question}
{_facts_block(facts)}
PREVIOUS SQL:
{sql}

Before assuming there is no matching data, reconsider whether the query is correct:
- Does the entity being searched for (a product, company or person name) live in a DIFFERENT table than the one searched?
  If so, JOIN through the linking table (deals -> line_items -> products, or deals -> contacts) instead of filtering an unrelated column.
- Is the WHERE clause using the right column for this kind of value? Remove any filter the question did not ask for.
If the previous query is already correct, return it unchanged. Output ONLY the SQL query, no explanation.

SQL:
"""


def _prepare_sql(raw):
    return auto_quote_identifiers(fix_sql_dialect(clean_sql(raw)), schema_dict)


def _same_sql(a, b):
    norm = lambda s: re.sub(r"\s+", " ", s.strip().rstrip(";")).lower()
    return norm(a) == norm(b)


def _first_line(err):
    return (str(err).strip().splitlines() or [""])[0].strip()


class DatabaseUnavailable(RuntimeError):
    """The database could not be reached (connection-level failure). Never offered a retry."""


def _db_down(e):
    """True for connection-level failures (system problem), False for ordinary SQL errors."""
    return isinstance(e, (psycopg2.OperationalError, psycopg2.InterfaceError)) and not isinstance(e, psycopg2.errors.QueryCanceled)


def _explain(conn, sql):
    """Asks PostgreSQL to plan the query WITHOUT running it. Returns an error line or None."""
    try:
        conn.rollback()
        cur = conn.cursor()
        cur.execute("EXPLAIN " + sql.rstrip().rstrip(";"))
        cur.fetchall()
        cur.close()
        conn.rollback()                  # end the transaction now (see _execute)
        return None
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        if _db_down(e):
            raise DatabaseUnavailable(f"database connection problem: {e}")
        return _first_line(e)


def _execute(conn, sql):
    """Runs the query once. Returns (rows, columns, error_line)."""
    try:
        conn.rollback()
        cur = conn.cursor()
        cur.execute(sql)
        rows = cur.fetchall()
        columns = [d[0] for d in cur.description] if cur.description else []
        cur.close()
        # End the read-only transaction now. Otherwise the connection waits "idle in transaction" while the model
        # writes the next query, and the database closes it after 60 s (copilot_app: idle_in_transaction_session_timeout)
        # -- which happened when the model server was busy with other questions.
        conn.rollback()
        return rows, columns, None
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        if _db_down(e):
            raise DatabaseUnavailable(f"database connection problem: {e}")
        return [], [], _first_line(e)
