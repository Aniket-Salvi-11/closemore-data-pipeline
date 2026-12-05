"""
copilot_selftest.py -- checks the whole Cleo / AI Copilot setup, layer by layer, and says WHY a check failed.

Read only: it changes nothing (no database writes, no uploads, no indexing). It never prints secret values.
The one exception is opt-in: --log-write-test writes one tiny text file into the log folder in S3.

=====================================================================================================================
INSTRUCTIONS FOR CLAUDE CODE  (the developer only hands you this file; do all steps yourself)
=====================================================================================================================
Goal: run this self-test, find out why the Cleo chat shows "The assistant is not available right now", fix what is
in the developer's own setup, and write a short report.

Rules
  - Read-only commands (docker ps, docker logs, reading files, running this test) need no approval.
  - Never print, log or commit secret values (.env values, keys, passwords, cookies). Refer to settings by NAME.
  - You MAY fix: the AI service's .env (then restart its container) and the WEBSITE's own code/config (proxy route,
    COPILOT_URL, timeouts, CSRF exemption, Docker network). Say in one line what you change before changing it.
  - You may NOT change: the AI code (backend/*.py except this file's location), db/*.sql, the database's roles,
    policies or row level security, or anything on a live/shared server. If a fix needs one of these: stop and put
    it in the report for the AI team.
  - Windows / PowerShell: run one command at a time; quote paths that contain spaces.

Steps
  1. Find COPILOT_DIR: the folder with backend/server.py, backend/website_connector.py, db/prod_migration.sql and
     Dockerfile (its name is not fixed). Copy this file into COPILOT_DIR/backend/ if it is not there yet.
  2. Find the AI container: `docker ps` (image closemore-copilot, or the container publishing port 8000).
     If none is running: `docker ps -a`, `docker logs <name> --tail 80`, and start it (`docker start <name>`).
  3. Run the AI-side test INSIDE that container (no venv needed):
         docker cp "<COPILOT_DIR>/backend/copilot_selftest.py" <container>:/app/
         docker exec <container> python copilot_selftest.py --list-users
         docker exec <container> python copilot_selftest.py --user <a Sales_Rep User_ID from the list>
  4. Fix failures from the TOP down (an early failure, e.g. database or model server, causes later ones). Each
     failure prints "fix:". After a fix, run step 3 again. Typical:
       - model server unreachable (section 4): the AI team's server is switched off. Not fixable here: report it.
       - database connect / localhost inside Docker: put both containers on one Docker network
         (`docker network create cleo; docker network connect cleo <db>; docker network connect cleo <ai>`) and
         use the database container's name as COPILOT_DB_HOST / POSTGRES_HOST; SSL error on a local database:
         PGSSLMODE=disable. Then recreate the AI container with the same `docker run` options + --env-file .env.
       - schema values missing (section 3): follow Step 4 of CLAUDE_CODE_SETUP_TASK.md (Run A + Run B + merge).
  5. Website proxy test. Find in the website code: the route for POST <api-base>/ask, how it reaches the AI
     (COPILOT_URL), its HTTP client timeout and any nginx/proxy timeout, and how login works.
       - From the developer's machine (needs Python with requirements.txt; use the website backend's real address):
             python "<COPILOT_DIR>/backend/copilot_selftest.py" --quick --site <website backend url>
         This checks the route exists and refuses users who are not logged in.
       - For the logged-in check you need a session cookie. Get one yourself if the website has a local dev login
         you can call with a seeded test account documented in its own code/README/.env.example (log in with curl
         or Python, take the cookie, never print it). Then add: --cookie "<cookie>". If no such account exists,
         mark this one check "needs the developer: copy the Cookie header from DevTools" and continue.
       - Read the proxy code and compare it with docs/WEBSITE_FRONTEND_GUIDE.md section 2.1 (headers, user id from
         the server session, status passed through unchanged, 150 s timeout). Fix differences in the website code.
  6. Run steps 3 and 5 once more. Then copy the report out of the container into COPILOT_DIR:
         docker cp <container>:/app/selftest_report.txt "<COPILOT_DIR>/selftest_report.txt"
     and finish with ONE chat message for the AI team, in this order:
       a) "Cleo self-test report": what failed, what you changed (file list, no secrets), what still fails and why;
       b) the FULL contents of selftest_report.txt in a code block (it holds no secrets; check anyway that no
          password, key or cookie appears, and replace any you find with ***);
       c) the saved path of selftest_report.txt.
     The developer copies that message to the AI team.
=====================================================================================================================

Options
    --user ID         a real active users."User_ID" to test with (default: RBAC_LOOKUP_USER)
    --list-users      list a few active users per role (ids, roles, regions) to choose test users, then exit
    --ai URL          address of the AI service (default http://localhost:8000)
    --site URL        website address, to also test the website proxy, e.g. https://dev.closemore.in
    --cookie TEXT     a logged-in session cookie for --site, e.g. "connect.sid=..." (from browser DevTools)
    --api-base PATH   the widget's data-api-base (default /api/copilot)
    --s3-key KEY      an existing PDF key under WEBSITE_DOCS_PREFIX, to test reading it
    --log-write-test  also check that the AI may write its logs to S3 (writes <LOG_S3_PREFIX>selftest/<host>.txt,
                      a few bytes, deleted automatically with the other logs after 40 days)
    --deal-docs-write-test  also check that the AI may store deal documents (writes, reads and deletes again
                      <DEAL_DOCS_PREFIX>selftest/<host>.txt, a few bytes)
    --quick           skip the slow checks (real question to the AI, model generation)

At the end it prints a summary and writes selftest_report.txt (no secrets) to send to the AI team.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import time

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:  # noqa: BLE001
    pass

try:
    import requests
except ImportError:
    print("The 'requests' package is missing: run  python -m pip install -r requirements.txt")
    sys.exit(2)

RESULTS = []          # (section, name, status, reason, fix)
PASS, FAIL, WARN, SKIP = "PASS", "FAIL", "WARN", "SKIP"
SYMBOL = {PASS: "[ OK ]", FAIL: "[FAIL]", WARN: "[WARN]", SKIP: "[SKIP]"}


def env(name, default=""):
    return (os.getenv(name) or default).strip()


def record(section, name, status, reason="", fix=""):
    RESULTS.append((section, name, status, reason, fix))
    line = f"  {SYMBOL[status]} {name}"
    if reason:
        line += f"  --  {reason}"
    print(line)
    if fix and status in (FAIL, WARN):
        print(f"         fix: {fix}")


def section(title):
    print(f"\n== {title} " + "=" * max(3, 70 - len(title)))


def short(e, n=160):
    text = " ".join(str(e).split())
    return text[:n] + ("..." if len(text) > n else "")


# ------------------------------------------------------------------------------------------------ 1. settings

def log_settings():
    """(bucket, prefix) the log upload uses: same defaults as log_uploader.py. An EMPTY LOG_S3_BUCKET in .env = off."""
    bucket = os.environ.get("LOG_S3_BUCKET", "dev-closemore").strip()
    prefix = os.environ.get("LOG_S3_PREFIX", "copilot-logs/prod/").strip().lstrip("/")
    return bucket, (prefix if prefix.endswith("/") else prefix + "/")


def deal_docs_settings():
    """(bucket, prefix) for deal documents: same defaults as copilot_docs.py (an empty value = the default)."""
    bucket = os.environ.get("DEAL_DOCS_BUCKET", "").strip() or "dev-closemore"
    prefix = (os.environ.get("DEAL_DOCS_PREFIX", "").strip() or "copilot-docs/prod/deals/").lstrip("/")
    return bucket, (prefix if prefix.endswith("/") else prefix + "/")


def check_settings():
    section("1. Settings (.env)")
    required = ["COPILOT_DB_HOST", "COPILOT_DB_NAME", "COPILOT_DB_USER", "COPILOT_DB_PASSWORD", "COPILOT_RBAC_SECRET",
                "RBAC_LOOKUP_USER", "COPILOT_SERVICE_KEY", "BRAIN_URL", "SQL_RAG_URL",
                "POSTGRES_HOST", "POSTGRES_PORT", "POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD",
                "AWS_REGION", "WEBSITE_DOCS_BUCKET", "WEBSITE_DOCS_PREFIX", "VECTOR_BUCKET", "DOCS_INDEX"]
    missing = [n for n in required if not env(n)]
    if missing:
        record("settings", "required settings are filled", FAIL, "empty: " + ", ".join(missing),
               "fill these lines in .env (see Cleo_Integration_env.txt), then restart the AI container")
    else:
        record("settings", "required settings are filled", PASS)

    fixed = {"RBAC_MODE": "production", "WEBSITE_AUTH_MODE": "service", "DOCUMENT_UPLOADS": "off"}
    for name, want in fixed.items():
        got = env(name).lower()
        record("settings", f"{name} = {want}", PASS if got == want else FAIL,
               "" if got == want else f"is '{got or '(empty)'}'", f"set {name}={want}")

    legacy = env("LEGACY_DOCS_INDEX")
    record("settings", "LEGACY_DOCS_INDEX is empty", PASS if not legacy else FAIL,
           "" if not legacy else "it is set: admins would search the AI team's old demo index",
           "set LEGACY_DOCS_INDEX= (empty)")

    key = env("COPILOT_SERVICE_KEY")
    if key:
        record("settings", "COPILOT_SERVICE_KEY is long enough", PASS if len(key) >= 32 else FAIL,
               "" if len(key) >= 32 else f"only {len(key)} characters",
               "use 64 random characters; the same value must be in the website backend config")

    if env("COPILOT_DB_USER") and env("COPILOT_DB_USER") != "copilot_app":
        record("settings", "COPILOT_DB_USER is copilot_app", FAIL, f"is '{env('COPILOT_DB_USER')}'",
               "the AI must log in as copilot_app (created by db/prod_migration.sql)")
    if env("POSTGRES_USER") and env("POSTGRES_USER") != "copilot_app":
        record("settings", "POSTGRES_USER is copilot_app", WARN, f"is '{env('POSTGRES_USER')}'",
               "use the copilot_app login here too; never the website's own database login")

    prefix = env("WEBSITE_DOCS_PREFIX")
    if prefix and not prefix.endswith("/"):
        record("settings", "WEBSITE_DOCS_PREFIX ends with /", WARN, f"is '{prefix}'", f"use '{prefix}/'")

    # Logs and speed. The defaults are written in log_uploader.py / config.py; a line in .env overrides them.
    bucket, log_prefix = log_settings()
    if bucket:
        record("settings", "log upload to S3 is ON", PASS, f"s3://{bucket}/{log_prefix} every "
               f"{env('LOG_UPLOAD_MINUTES', '20')} min")
        for name, default in (("DOCS_PREFIX", "rbac-demo/"), ("WEBSITE_DOCS_PREFIX", "")):
            docs = env(name, default).lstrip("/")
            if docs and log_prefix.startswith(docs):
                record("settings", "log folder is outside the documents folder", FAIL,
                       f"LOG_S3_PREFIX '{log_prefix}' is inside {name} '{docs}' (the upload switches itself off)",
                       "set LOG_S3_PREFIX=copilot-logs/prod/ (or remove the line to use that default)")
    else:
        record("settings", "log upload to S3 is ON", WARN, "LOG_S3_BUCKET is set empty in .env: logs stay on this "
               "machine only", "fine on a developer laptop; on the dev/live server remove the LOG_S3_BUCKET line")
    record("settings", "questions answered at the same time", PASS,
           f"MAX_PARALLEL_QUESTIONS={env('MAX_PARALLEL_QUESTIONS', '4')}, PARALLEL_BOTH={env('PARALLEL_BOTH', '1')}")

    for name in ("COPILOT_DB_HOST", "POSTGRES_HOST"):
        if env(name) in ("localhost", "127.0.0.1") and os.path.exists("/.dockerenv"):
            record("settings", f"{name} inside Docker", FAIL,
                   "'localhost' inside a container is the container itself, not the database",
                   "use the database container's name (same Docker network) or host.docker.internal")


# ------------------------------------------------------------------------------------------------ 2. database

def db_connect():
    import psycopg2
    return psycopg2.connect(host=env("COPILOT_DB_HOST"), port=int(env("COPILOT_DB_PORT", "5432")),
                            dbname=env("COPILOT_DB_NAME"), user=env("COPILOT_DB_USER", "copilot_app"),
                            password=env("COPILOT_DB_PASSWORD"), sslmode=env("PGSSLMODE", "require"),
                            connect_timeout=10, application_name="copilot-selftest")


def db_error_fix(e):
    t = str(e).lower()
    if "password authentication failed" in t:
        return "wrong COPILOT_DB_PASSWORD (set it again: alter role copilot_app password '...';)"
    if "does not exist" in t and "role" in t:
        return "copilot_app does not exist in this database server: run db/prod_migration.sql first"
    if "does not exist" in t and "database" in t:
        return "wrong COPILOT_DB_NAME"
    if "ssl" in t:
        return "SSL problem: for a local Docker database without SSL set PGSSLMODE=disable"
    if "could not connect" in t or "connection refused" in t or "timeout" in t or "could not translate" in t:
        return ("database not reachable from here: check COPILOT_DB_HOST/PORT; inside Docker use the database "
                "container's name or host.docker.internal, not localhost")
    if "no pg_hba.conf entry" in t:
        return "the database refuses this machine: allow copilot_app from the AI server in pg_hba.conf"
    return "see the error text"


def check_database(test_user):
    section("2. Database (as copilot_app)")
    try:
        import psycopg2  # noqa: F401
    except ImportError:
        record("database", "psycopg2 installed", FAIL, "", "python -m pip install -r requirements.txt")
        return None
    if not env("COPILOT_DB_HOST"):
        record("database", "connect", SKIP, "COPILOT_DB_HOST is empty")
        return None
    try:
        conn = db_connect()
    except Exception as e:  # noqa: BLE001
        record("database", "connect", FAIL, short(e), db_error_fix(e))
        return None
    record("database", "connect", PASS, f"{env('COPILOT_DB_HOST')}:{env('COPILOT_DB_PORT', '5432')}/{env('COPILOT_DB_NAME')}")
    conn.autocommit = True
    cur = conn.cursor()

    try:
        cur.execute("select current_user, rolsuper, rolbypassrls from pg_roles where rolname = current_user")
        who, sup, bypass = cur.fetchone()
        ok = who == "copilot_app" and not sup and not bypass
        record("database", "logged in as limited copilot_app", PASS if ok else FAIL,
               f"user={who} superuser={sup} bypassrls={bypass}",
               "the AI must use copilot_app (no superuser, no bypass)")
    except Exception as e:  # noqa: BLE001
        record("database", "login role", WARN, short(e))

    try:
        cur.execute("select count(*) from information_schema.schemata where schema_name = 'rbac'")
        has = cur.fetchone()[0] == 1
        record("database", "migration applied (schema rbac)", PASS if has else FAIL,
               "" if has else "schema rbac not found", "run db/prod_migration.sql on this database")
    except Exception as e:  # noqa: BLE001
        record("database", "migration applied", FAIL, short(e), "run db/prod_migration.sql on this database")

    try:   # Update 3: deal documents (db/prod_migration.sql section 5)
        cur.execute("""select exists (select 1 from pg_proc p join pg_namespace n on n.oid = p.pronamespace
                                       where n.nspname = 'rbac' and p.proname = 'doc_create_for_deal'),
                              coalesce((select pg_get_expr(polqual, polrelid) like '%can_see_doc(%' from pg_policy
                                         where polname = 'copilot_documents_select'), false)""")
        fn, pol = cur.fetchone()
        record("database", "deal documents rules applied (Update 3)", PASS if fn and pol else FAIL,
               "" if fn and pol else f"functions={fn} padlock policy={pol}",
               "run db/prod_migration.sql again (UPDATE_2_AND_3_FOR_MAIN_DEVELOPER.md, step 2)")
    except Exception as e:  # noqa: BLE001
        record("database", "deal documents rules applied (Update 3)", WARN, short(e))

    try:
        cur.execute("select count(*) from deals")
        n = cur.fetchone()[0]
        record("database", "no signed user -> 0 deals (security on)", PASS if n == 0 else FAIL,
               f"{n} deals visible without a user",
               "" if n == 0 else "row rules are not active for copilot_app: re-run db/prod_migration.sql and report to the AI team")
    except Exception as e:  # noqa: BLE001
        record("database", "read deals table", FAIL, short(e),
               "table missing or no permission: is this the CRM database, and was db/prod_migration.sql run?")

    try:
        cur.execute('select "Password" from users limit 1')
        record("database", "passwords are NOT readable", FAIL, "copilot_app can read users.Password",
               "report to the AI team: grants are wrong")
    except Exception:  # noqa: BLE001 -- the expected outcome
        record("database", "passwords are NOT readable", PASS)
    conn.close()

    # signed identity: the same thing the AI does for every question
    user = None
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import copilot_rbac as rbac
        for label, uid in (("RBAC_LOOKUP_USER", env("RBAC_LOOKUP_USER")), ("--user", test_user)):
            if not uid or (label == "--user" and uid == env("RBAC_LOOKUP_USER")):
                continue
            u = rbac.load_user(uid)
            if not u:
                record("database", f"signed identity works for {label} ({uid})", FAIL,
                       "the user's own row is not visible",
                       "either COPILOT_RBAC_SECRET differs from `select secret from rbac.app_secret;`, "
                       "or this User_ID does not exist / is not Active")
                continue
            c = rbac.connect_as(uid)
            try:
                with c.cursor() as k:
                    k.execute("select count(*) from deals")
                    deals = k.fetchone()[0]
            finally:
                c.close()
            record("database", f"signed identity works for {label} ({uid})", PASS,
                   f"role={u.role} regions={','.join(u.regions) or '-'} deals visible={deals}")
            if label == "RBAC_LOOKUP_USER" and u.role not in ("System_Admin", "Admin"):
                record("database", "RBAC_LOOKUP_USER is a system admin", WARN, f"role is {u.role}",
                       "use the User_ID of an active System_Admin")
            if label == "--user" or not test_user:
                user = u
    except Exception as e:  # noqa: BLE001
        record("database", "signed identity", FAIL, short(e), db_error_fix(e))
    return user


# ------------------------------------------------------------------------------------------------ 3. schema.json

def check_schema():
    section("3. schema.json (what the model knows)")
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), env("SCHEMA_PATH", "schema.json"))
    try:
        schema = json.load(open(path, encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        record("schema", "schema.json readable", FAIL, short(e), "run build_schema.py (task file, Step 4)")
        return
    record("schema", "schema.json readable", PASS, f"{len(schema)} tables")
    deals = schema.get("deals") or {}
    if not deals:
        record("schema", "deals table present", FAIL, "", "run build_schema.py with the copilot_app login")
        return
    status = (deals.get("values") or {}).get("Status") or []
    stage = (deals.get("values") or {}).get("Current_Stage") or []
    ok = len(status) > 1 and len(stage) > 1
    record("schema", "real category values present", PASS if ok else FAIL,
           f"Status={status or 'none'}; {len(stage)} stages",
           "values missing: do Run B + merge from the task file, Step 4 (otherwise answers about won/lost/closed are wrong)")


# ------------------------------------------------------------------------------------------------ 4. models

def check_models(quick):
    section("4. Model servers")
    for name, model_env, default_model in (("BRAIN_URL", "BRAIN_MODEL", "llama-finetuned"),
                                           ("SQL_RAG_URL", "SQL_RAG_MODEL", "llama-base")):
        url = env(name)
        if not url:
            record("models", name, FAIL, "empty", "fill it (see Cleo_Integration_env.txt)")
            continue
        base = url.split("/v1/")[0]
        reach, why = False, ""
        for path in ("/health", "/v1/models"):
            try:
                r = requests.get(base + path, timeout=10)
                if r.ok:
                    reach = True
                    break
                why = f"http {r.status_code} on {path}"
            except Exception as e:  # noqa: BLE001
                why = short(e, 100)
        record("models", f"{name} reachable", PASS if reach else FAIL, why if not reach else base,
               "this machine/container cannot reach the model server: check internet/VPN/firewall and the URL")
        if not reach or quick:
            continue
        t0 = time.time()
        try:
            r = requests.post(url, json={"model": env(model_env, default_model), "max_tokens": 3, "temperature": 0,
                                         "messages": [{"role": "user", "content": "Reply with OK"}], "stream": False},
                              timeout=(10, 120))
            r.raise_for_status()
            text = r.json()["choices"][0]["message"]["content"]
            secs = time.time() - t0
            record("models", f"{name} answers", PASS if secs < 60 else WARN,
                   f"{secs:.1f}s, reply={text.strip()[:20]!r}",
                   "very slow: the server may be busy or loading; one question needs several of these calls")
        except Exception as e:  # noqa: BLE001
            record("models", f"{name} answers", FAIL, short(e), "the model server is up but cannot generate: tell the AI team")


# ------------------------------------------------------------------------------------------------ 5. AWS

def check_aws(s3_key, log_write_test=False, deal_docs_write_test=False):
    section("5. AWS (documents)")
    try:
        import boto3
        from botocore.exceptions import ClientError, NoCredentialsError
    except ImportError:
        record("aws", "boto3 installed", FAIL, "", "python -m pip install -r requirements.txt")
        return
    region = env("AWS_REGION", "ap-south-1")
    try:
        boto3.client("sts", region_name=region).get_caller_identity()
        record("aws", "AWS credentials valid", PASS)
    except NoCredentialsError:
        record("aws", "AWS credentials valid", FAIL, "no credentials", "fill AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY")
        return
    except Exception as e:  # noqa: BLE001
        record("aws", "AWS credentials valid", FAIL, short(e), "wrong or deactivated AWS key")
        return

    log_bucket, log_prefix = log_settings()
    if not log_bucket:
        record("aws", "AI may write logs to S3", SKIP, "log upload is off (LOG_S3_BUCKET is empty)")
    elif not log_write_test:
        record("aws", "AI may write logs to S3", SKIP, "run again with --log-write-test to check it")
    else:
        key = f"{log_prefix}selftest/{socket.gethostname() or 'server'}.txt"
        try:
            boto3.client("s3", region_name=region).put_object(
                Bucket=log_bucket, Key=key, Body=f"Cleo self-test {time.strftime('%Y-%m-%d %H:%M:%S')}\n".encode(),
                ContentType="text/plain", ServerSideEncryption="AES256")
            record("aws", "AI may write logs to S3", PASS, f"s3://{log_bucket}/{key}")
        except ClientError as e:
            code = e.response.get("Error", {}).get("Code", "")
            record("aws", "AI may write logs to S3", FAIL, code,
                   f"give the AI's AWS key s3:PutObject on arn:aws:s3:::{log_bucket}/copilot-logs/* "
                   "(INTEGRATION_CHANGES.md, Update 2)")

    deal_bucket, deal_prefix = deal_docs_settings()
    if env("DEAL_DOCUMENTS").lower() == "off":
        record("aws", "AI may store deal documents", SKIP, "DEAL_DOCUMENTS=off")
    elif not deal_docs_write_test:
        record("aws", "AI may store deal documents", SKIP, "run again with --deal-docs-write-test to check it")
    else:
        key = f"{deal_prefix}selftest/{socket.gethostname() or 'server'}.txt"
        s3w, step = boto3.client("s3", region_name=region), "s3:PutObject"
        try:
            s3w.put_object(Bucket=deal_bucket, Key=key, Body=b"Cleo self-test\n", ContentType="text/plain")
            step = "s3:GetObject"
            s3w.get_object(Bucket=deal_bucket, Key=key)["Body"].read()
            step = "s3:DeleteObject"
            s3w.delete_object(Bucket=deal_bucket, Key=key)
            record("aws", "AI may store deal documents", PASS, f"s3://{deal_bucket}/{deal_prefix} (write, read, delete)")
        except ClientError as e:
            code = e.response.get("Error", {}).get("Code", "")
            record("aws", "AI may store deal documents", FAIL, f"{step}: {code}",
                   f"give the AI's AWS key s3:PutObject, s3:GetObject, s3:DeleteObject on "
                   f"arn:aws:s3:::{deal_bucket}/{deal_prefix}* (UPDATE_2_AND_3_FOR_MAIN_DEVELOPER.md, step 4)")

    bucket, prefix = env("WEBSITE_DOCS_BUCKET"), env("WEBSITE_DOCS_PREFIX")
    s3 = boto3.client("s3", region_name=region)
    if not bucket:
        record("aws", "docs bucket/folder accessible", SKIP, "WEBSITE_DOCS_BUCKET is empty")
    elif s3_key:
        if prefix and not s3_key.startswith(prefix):
            record("aws", "test PDF is inside WEBSITE_DOCS_PREFIX", FAIL, f"'{s3_key}' is outside '{prefix}'",
                   "the website must store PDFs under WEBSITE_DOCS_PREFIX")
        try:
            s3.head_object(Bucket=bucket, Key=s3_key)
            record("aws", "AI can read the test PDF", PASS, f"s3://{bucket}/{s3_key}")
        except ClientError as e:
            code = e.response.get("Error", {}).get("Code")
            record("aws", "AI can read the test PDF", FAIL, f"{code}",
                   "404: wrong key or bucket; 403: the AWS key lacks s3:GetObject on this folder")
    else:
        try:
            s3.list_objects_v2(Bucket=bucket, Prefix=prefix, MaxKeys=1)
            record("aws", "docs bucket/folder accessible", PASS, f"s3://{bucket}/{prefix}")
        except ClientError as e:
            code = e.response.get("Error", {}).get("Code")
            if code == "AccessDenied":
                record("aws", "docs bucket/folder accessible", WARN, "cannot list (fine if the key only has GetObject)",
                       "re-run with --s3-key <a PDF key> to test reading a real file")
            else:
                record("aws", "docs bucket/folder accessible", FAIL, code, "check WEBSITE_DOCS_BUCKET and AWS_REGION")

    if not env("VECTOR_BUCKET") or not env("DOCS_INDEX"):
        record("aws", "vector index exists", SKIP, "VECTOR_BUCKET or DOCS_INDEX is empty")
        return
    try:
        s3v = boto3.client("s3vectors", region_name=region)
        idx = s3v.get_index(vectorBucketName=env("VECTOR_BUCKET"), indexName=env("DOCS_INDEX")).get("index", {})
        dim, metric = idx.get("dimension"), idx.get("distanceMetric")
        ok = dim == 384 and str(metric).lower() == "cosine"
        record("aws", "vector index exists (384, cosine)", PASS if ok else FAIL, f"dimension={dim} metric={metric}",
               "the index must be 384 dimensions, cosine")
    except Exception as e:  # noqa: BLE001
        record("aws", "vector index exists", FAIL, short(e),
               "check VECTOR_BUCKET / DOCS_INDEX / AWS_REGION, and s3vectors:GetIndex permission")


# ------------------------------------------------------------------------------------------------ 6. AI service

def check_ai_service(ai, user, quick):
    section(f"6. AI service ({ai})")
    try:
        r = requests.get(ai + "/health", timeout=20)
        h = r.json()
        bad = [k for k in ("brain_endpoint", "sql_rag_endpoint") if h.get(k) != "ok"]
        record("ai", "/health", PASS if r.ok and not bad else FAIL, json.dumps(h)[:150],
               "a model server is not reachable from the AI service" if bad else "")
    except Exception as e:  # noqa: BLE001
        record("ai", "/health", FAIL, short(e),
               "the AI service is not running or not reachable here: docker ps / docker logs closemore-copilot")
        return

    try:
        r = requests.post(ai + "/v1/ask", json={"question": "hello", "session_id": "selftest-nokey"}, timeout=30)
        record("ai", "no service key -> 401", PASS if r.status_code == 401 else FAIL, f"got {r.status_code}",
               "the AI accepts calls without the service key: check WEBSITE_AUTH_MODE=service")
    except Exception as e:  # noqa: BLE001
        record("ai", "no service key -> 401", FAIL, short(e))

    if env("DEAL_DOCUMENTS").lower() != "off":
        try:   # Update 3: deal documents routes
            r = requests.get(ai + "/v1/deals/by-name", params={"name": "selftest"}, timeout=30)
            record("ai", "deal documents routes exist (no service key -> 401)", PASS if r.status_code == 401 else FAIL,
                   f"got {r.status_code}", "404: the AI service runs the old code; pull Update 3 and rebuild the image")
        except Exception as e:  # noqa: BLE001
            record("ai", "deal documents routes exist", FAIL, short(e))

    key = env("COPILOT_SERVICE_KEY")
    if not user:
        record("ai", "real question", SKIP, "no working test user (see section 2)")
        return
    if quick:
        record("ai", "real question", SKIP, "--quick")
        return
    headers = {"X-Copilot-Service-Key": key, "X-Copilot-User-Id": user.user_id}
    t0 = time.time()
    try:
        r = requests.post(ai + "/v1/ask", headers=headers, timeout=200,
                          json={"question": "How many deals do I have?", "session_id": "selftest-%d" % int(t0)})
        secs = time.time() - t0
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        if r.status_code == 200:
            answer = " ".join(str(body.get("answer") or body.get("choice_prompt") or "").split())[:120]
            record("ai", "real question as test user", PASS, f"{secs:.0f}s, route={body.get('route')}, answer={answer!r}")
            if secs > 120:
                record("ai", "answer time", WARN, f"{secs:.0f}s", "close to the 150 s limit: the model servers are slow/busy")
            rid = body.get("request_id")
            if rid:
                f = requests.post(ai + "/v1/feedback", headers=headers, timeout=30,
                                  json={"request_id": rid, "rating": "up", "comment": "selftest"})
                record("ai", "feedback", PASS if f.status_code == 200 else FAIL, f"got {f.status_code}")
        else:
            record("ai", "real question as test user", FAIL, f"status {r.status_code}: {short(body or r.text)}",
                   "401: COPILOT_SERVICE_KEY / user id not accepted; 500: see docker logs closemore-copilot")
    except Exception as e:  # noqa: BLE001
        record("ai", "real question as test user", FAIL, short(e), "see docker logs closemore-copilot --tail 100")


# ------------------------------------------------------------------------------------------------ 7. website proxy

def check_proxy(site, cookie, api_base, quick):
    section(f"7. Website proxy ({site}{api_base})")
    url = site.rstrip("/") + api_base.rstrip("/")
    try:
        r = requests.post(url + "/ask", json={"question": "hello", "session_id": "selftest-proxy-nologin"}, timeout=30)
        record("proxy", "not logged in -> 401", PASS if r.status_code == 401 else FAIL, f"got {r.status_code}",
               "404: the proxy route does not exist at this path (check data-api-base); "
               "200/5xx: the proxy must answer 401 itself when nobody is logged in")
    except Exception as e:  # noqa: BLE001
        record("proxy", "not logged in -> 401", FAIL, short(e), "the website is not reachable from here")
        return
    for path in ("/stop", "/question-deleted"):     # Update 2: the Stop button and deleting a stopped question
        try:
            r = requests.post(url + path, json={"client_request_id": "selftest-proxy-0000"}, timeout=30)
            record("proxy", f"route {path} exists (not logged in -> 401)", PASS if r.status_code == 401 else FAIL,
                   f"got {r.status_code}",
                   f"404: add the route POST <api-base>{path}, forwarded exactly like /ask "
                   "(INTEGRATION_CHANGES.md, Update 2)")
        except Exception as e:  # noqa: BLE001
            record("proxy", f"route {path} exists", FAIL, short(e))
    if not cookie:
        record("proxy", "logged-in question", SKIP, "no --cookie given")
        return
    h = {"Cookie": cookie}
    try:
        r = requests.post(url + "/feedback", headers=h, timeout=30, json={"request_id": "does-not-exist", "rating": "up"})
        record("proxy", "AI errors passed through (404, not 500)", PASS if r.status_code == 404 else FAIL,
               f"got {r.status_code}",
               "401: the proxy sends a wrong key or no user id; 500/502: the proxy turns AI errors into its own "
               "error (make the HTTP client not throw on 4xx/5xx); 504: AI not reachable from the website backend")
    except Exception as e:  # noqa: BLE001
        record("proxy", "AI errors passed through", FAIL, short(e))
    if quick:
        return
    t0 = time.time()
    try:
        r = requests.post(url + "/ask", headers=h, timeout=200,
                          json={"question": "How many deals do I have?", "session_id": "selftest-proxy-%d" % int(t0)})
        secs = time.time() - t0
        if r.status_code == 200:
            record("proxy", "logged-in question through the website", PASS, f"{secs:.0f}s")
        else:
            hint = ""
            if r.status_code in (502, 503, 504) and (25 <= secs <= 35 or 55 <= secs <= 65):
                hint = (f"failed after ~{secs:.0f}s: a timeout in the website backend / nginx / load balancer is "
                        "too short; it must be about 150 s")
            elif r.status_code == 401:
                hint = "the cookie is not a valid login, or the proxy sends a wrong COPILOT_SERVICE_KEY / user id"
            elif r.status_code in (502, 503, 504):
                hint = "the website backend cannot reach the AI service (COPILOT_URL; localhost inside Docker?)"
            else:
                hint = "see the website backend's log"
            record("proxy", "logged-in question through the website", FAIL, f"status {r.status_code} after {secs:.0f}s",
                   hint)
    except Exception as e:  # noqa: BLE001
        record("proxy", "logged-in question through the website", FAIL, short(e))


# ------------------------------------------------------------------------------------------------ test users

def list_users():
    """A few active users per role, read as RBAC_LOOKUP_USER (a system admin sees the users of its company)."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import copilot_rbac as rbac
    lookup = env("RBAC_LOOKUP_USER")
    if not lookup:
        print("RBAC_LOOKUP_USER is empty: set it to the User_ID of an active system admin first.")
        return 1
    conn = rbac.connect_as(lookup)
    try:
        with conn.cursor() as cur:
            try:
                cur.execute('select "User_ID", "Role", "Region" from users '
                            'where coalesce("Status", \'Active\') ilike \'active\' order by "Role", "User_ID"')
            except Exception:  # noqa: BLE001 -- no Status column readable
                conn.rollback()
                cur.execute('select "User_ID", "Role", "Region" from users order by "Role", "User_ID"')
            rows = cur.fetchall()
    finally:
        conn.close()
    if not rows:
        print("No users visible: COPILOT_RBAC_SECRET or RBAC_LOOKUP_USER is wrong (run the full test for details).")
        return 1
    print(f"{'Role':<16}{'User_ID':<40}Region")
    shown = {}
    for uid, role, region in rows:
        if shown.get(role, 0) < 3:
            shown[role] = shown.get(role, 0) + 1
            print(f"{str(role):<16}{str(uid):<40}{region or '-'}")
    print("\nTest with at least one Sales_Rep and one admin:  python copilot_selftest.py --user <User_ID>")
    return 0


# ------------------------------------------------------------------------------------------------ main

def main():
    ap = argparse.ArgumentParser(description="Cleo / AI Copilot self-test (read only)")
    ap.add_argument("--user", default="")
    ap.add_argument("--ai", default="http://localhost:8000")
    ap.add_argument("--site", default="")
    ap.add_argument("--cookie", default="")
    ap.add_argument("--api-base", default="/api/copilot")
    ap.add_argument("--s3-key", default="")
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--log-write-test", action="store_true")
    ap.add_argument("--deal-docs-write-test", action="store_true")
    ap.add_argument("--list-users", action="store_true")
    a = ap.parse_args()

    if a.list_users:
        try:
            sys.exit(list_users())
        except Exception as e:  # noqa: BLE001
            print(f"Could not list users: {short(e)}\n-> {db_error_fix(e)}")
            sys.exit(1)

    def safe(name, fn, *args):
        """One broken section must never stop the others."""
        try:
            return fn(*args)
        except Exception as e:  # noqa: BLE001
            record(name, "section crashed", FAIL, f"{e.__class__.__name__}: {short(e)}", "send this line to the AI team")
            return None

    print("Cleo / AI Copilot self-test (read only, no secrets are printed)")
    safe("settings", check_settings)
    user = safe("database", check_database, a.user.strip())
    safe("schema", check_schema)
    safe("models", check_models, a.quick)
    safe("aws", check_aws, a.s3_key.strip(), a.log_write_test, a.deal_docs_write_test)
    safe("ai", check_ai_service, a.ai.rstrip("/"), user, a.quick)
    if a.site:
        safe("proxy", check_proxy, a.site, a.cookie, a.api_base, a.quick)
    else:
        section("7. Website proxy")
        record("proxy", "website proxy", SKIP, "run again with --site <url> --cookie <login cookie> to test it")

    counts = {s: sum(1 for r in RESULTS if r[2] == s) for s in (PASS, FAIL, WARN, SKIP)}
    print("\n" + "=" * 74)
    print(f"RESULT: {counts[PASS]} passed, {counts[FAIL]} failed, {counts[WARN]} warnings, {counts[SKIP]} skipped")
    fails = [r for r in RESULTS if r[2] == FAIL]
    if fails:
        print("\nFix these first (top to bottom; a failure early on often causes the later ones):")
        for sec, name, _s, reason, fix in fails:
            print(f"  - [{sec}] {name}: {reason}" + (f"\n      -> {fix}" if fix else ""))
    else:
        print("All checks passed." if not counts[WARN] else "No failures; check the warnings above.")

    try:
        with open("selftest_report.txt", "w", encoding="utf-8") as f:
            f.write(f"Cleo self-test {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
            for sec, name, s, reason, fix in RESULTS:
                f.write(f"{s:4}  [{sec}] {name}  {reason}" + (f"  | fix: {fix}" if fix and s in (FAIL, WARN) else "") + "\n")
        print("\nReport written to selftest_report.txt (no secrets). Send it to the AI team if something fails.")
    except Exception:  # noqa: BLE001
        pass
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
