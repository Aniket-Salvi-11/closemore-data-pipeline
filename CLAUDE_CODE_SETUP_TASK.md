# Task for Claude Code: connect the Cleo AI Copilot to the CloseMore website

**How to start (for the developer):** open the main CloseMore folder in VS Code (the one that contains the website
code AND the Copilot folder you downloaded from GitHub, whatever you named it), start Claude Code, and type:

> Find CLAUDE_CODE_SETUP_TASK.md in this workspace, read it and follow it step by step.

**Already set up, but Update 2 and Update 3 not done yet?** Do only these, in this order:
1. Pull the update.
2. Run `db/prod_migration.sql` again on the LOCAL copy only (Step 2). The shared database is the developer's step.
3. Step 6: the 2 new routes (`/stop`, `/question-deleted`) and the `/ask` body rule.
4. Check that the AI's AWS key has `s3:PutObject` on `arn:aws:s3:::dev-closemore/copilot-logs/*`, and
   `s3:PutObject`, `s3:GetObject`, `s3:DeleteObject` on `arn:aws:s3:::dev-closemore/copilot-docs/prod/deals/*`.
   Tell the developer if not; never change IAM yourself.
5. Step 5 (restart), Step 7 (rebuild the widget), Step 8.
6. Run the self-test with `--log-write-test --deal-docs-write-test` and `--site`.

Do NOT build a website screen or proxy routes for deal documents unless the developer asks for it
(`docs/DEAL_DOCUMENTS_API.md`). The short list for the developer is `UPDATE_2_AND_3_FOR_MAIN_DEVELOPER.md`.
**Update 2 already done?** Do only items 1, 2, 4 (deal folder), 5 (restart only) and 6 (`--deal-docs-write-test`).

---

## 0. Instructions for Claude Code (read fully before doing anything)

You are helping the website's main developer connect the **Cleo AI Copilot** (this folder, built by the AI team) to
the **CloseMore website** (the rest of the workspace). Work in the steps below, in order.

**Ground rules. These override everything else:**
1. **Ask before every change.** Before editing a file, creating a file, or running a command that changes anything
   (database, Docker, npm install, git), say in 2–3 lines what you will do and wait for "yes". Read-only commands
   (listing, reading files, `SELECT`, `\dt`) may run without asking.
2. **Never touch the live / shared database.** Database steps run only on a **local copy** (e.g. the Docker container
   `closemore-postgres`). If you are not sure which database a connection points to, stop and ask.
3. **Secrets:** never print, log, commit or paste secret values (passwords, keys, `COPILOT_SERVICE_KEY`,
   `COPILOT_RBAC_SECRET`, AWS keys). Refer to them by name only. Never commit `.env`. Check `.gitignore` covers it.
4. **Do not change the AI code.** Everything in this folder's `backend/`, `frontend/` and `db/` belongs to the AI team.
   The only exceptions: `.env` (you create it), `backend/schema.json` (generated in Step 4).
   RBAC (who sees what) is frozen: never edit `db/prod_migration.sql`, `backend/copilot_rbac.py` or the policies.
5. **Never run anything in `db/demo_reference/`.** Those are the AI team's demo scripts.
6. **Website code:** change only what Steps 6–7 need. Follow the website's existing style, framework and
   folder layout. Do not refactor or reformat other code.
7. **If something fails or does not match this document** (missing table, different column names, unexpected
   error): **stop, show the exact error, explain it in 2–3 lines, and wait.** Do not try workarounds, do not
   disable checks, do not switch security settings on/off by yourself.
8. **Windows / PowerShell:** the developer uses PowerShell. `<` redirection does not work; use
   `Get-Content file | docker exec -i ...`. Run one command at a time. Always use `psql -v ON_ERROR_STOP=1`.
9. At the end of each step, give a **short report**: done / result / anything the developer must do by hand.

**Read for background only when needed** (all in this folder): `HANDOFF_FOR_MAIN_DEVELOPER.md`,
`ARCHITECTURE.md`, `docs/DATABASE_HANDOFF.md`, `docs/INTEGRATION_GUIDE.md`, `docs/WEBSITE_FRONTEND_GUIDE.md`,
`docs/WIDGET_INTEGRATION.md`, `docs/API_CONTRACT.md`, `docs/SECRETS_HANDOVER.md`.

**The picture:**
```
Browser: Cleo widget (one JS file)
   |  POST /api/copilot/ask, /api/copilot/feedback   (website domain, login cookie)
   v
Website backend (existing code, any language)
   |  adds X-Copilot-Service-Key + X-Copilot-User-Id (user id from the WEBSITE's own session)
   v
AI service (this folder's backend/, Python, own Docker container, port 8000)
   |-- reads the CRM database as copilot_app (read only, row-level rules)
   |-- reads uploaded PDFs from S3, writes search vectors to S3 Vectors
   '-- calls two model servers (BRAIN_URL, SQL_RAG_URL)
```
The website backend and the AI service talk only over HTTP + JSON. The website does not run or import Python code.

---

## Step 1. Look around (read only)

1. **Find the Copilot folder.** Its name is not fixed (the developer may have renamed it or nested it). It is the
   folder that contains **this file** together with `backend/website_connector.py`, `db/prod_migration.sql` and
   `Dockerfile`. Search the workspace for those files, then call that folder **`COPILOT_DIR`** in your reports.
   Every relative path in this document (`backend/`, `db/`, `frontend/`, `.env`, `.env.example`) means
   `COPILOT_DIR/...`, and every command runs **from `COPILOT_DIR`** unless it says `cd`. Paths may contain spaces:
   always quote them (e.g. `cd "D:\some folder\copilot"`). If you find more than one copy, stop and ask which one.
2. Find the website project(s) in the workspace. Identify:
   - the **website backend**: language, framework, how login works (session cookie or JWT), where the logged-in
     user's id comes from, where routes are defined, how it reads config/env values, its HTTP client;
   - the **website frontend**: framework, the **shared layout / template used by all pages after login**, the
     login / sign-up / password-reset pages, the static files folder, where **logout** happens;
   - **document upload**: where the website uploads files to S3 and where it deletes them (if it exists yet);
   - the **local database**: Docker containers (`docker ps`), database names, which one holds the CRM.
3. Report what you found as a short table (including the full path of `COPILOT_DIR`), plus anything unclear.
   **Wait for the developer to confirm.**

---

## Step 2. Database (local copy only)

**Goal:** add the Copilot's read-only login and access rules. Only **adds** things; the website's tables, rows and
policies are not changed.

1. **Check the database is a real copy of the live CRM** (read only). Inside the container:
   ```
   docker exec -it <container> psql -U <superuser> -d <database>
   \l
   \dt *.*
   select count(*) from pg_policies;
   select rolsuper from pg_roles where rolname = current_user;
   ```
   Requirements:
   - the database contains these tables in schema `public`: `deals, deal_team_members, deal_contacts, line_items,
     contacts, users, pipelines, deal_types, products, organization_regions, organizations`;
   - **row level security is ON** for each of them, and the main app's own policies exist (the live server had 37);
   - the login is a **superuser**.

   ```
   select c.relname, c.relrowsecurity, pg_get_userbyid(c.relowner) as owner
   from pg_class c join pg_namespace n on n.oid = c.relnamespace
   where n.nspname = 'public' and c.relkind = 'r' and c.relname in ('deals','deal_team_members','deal_contacts',
     'line_items','contacts','users','pipelines','deal_types','products','organization_regions','organizations')
   order by 1;
   ```
   **If tables are missing or RLS is off: STOP.** The database is empty or not a copy of the live one. Tell the
   developer to restore a copy of the live database first (`pg_dump` from the server, schema with policies + data),
   and to send the result to the AI team. Do **not** switch RLS on yourself.

2. **Backup**, then run the migration (ask first):
   ```
   docker exec <container> pg_dump -U <superuser> -d <database> -Fc -f /tmp/before_copilot.dump
   Get-Content .\db\prod_migration.sql | docker exec -i <container> psql -v ON_ERROR_STOP=1 -U <superuser> -d <database>
   ```
   It creates: roles `copilot_app` (login), `copilot_ro`, `copilot_rules_owner`; schema `rbac`; policies
   `copilot_allow` / `copilot_rules` (for the Copilot role only); table `copilot_documents`.
   It must end with `COMMIT`. On any `ERROR`: stop (rule 7). Undo is `db/prod_rollback.sql`.

3. **Set the Copilot password.** The developer chooses a long random password and types it himself; do not
   generate it into the chat or a file other than `.env`:
   ```
   alter role copilot_app password '<long random password>';
   ```
4. **Signing secret.** The developer reads it himself and puts it only into `.env` as `COPILOT_RBAC_SECRET`:
   ```
   select secret from rbac.app_secret;
   ```
5. **Checks:**
   ```
   select count(*) from pg_policies where policyname like 'copilot%';   -- 23
   ```
   Then log in as `copilot_app`: `select count(*) from deals;` must return **0** (no signed user = nothing visible),
   and `select "Password" from users;` must fail with "permission denied".
6. Report.

---

## Step 3. Create `.env` for the AI service

1. Copy `.env.example` (this folder's root) to `.env` in the same folder. Check `.env` is git-ignored.
2. Fill it from the file the AI team sent (`Cleo_Integration_env.txt`). If the developer does not have it, these are
   the lines to set (all others keep the `.env.example` value):

   | Setting | Value |
   |---|---|
   | `RBAC_MODE` | `production` |
   | `WEBSITE_AUTH_MODE` | `service` |
   | `DOCUMENT_UPLOADS` | `off` |
   | `PGSSLMODE` | `require` for a server; `disable` only for a local Docker database without SSL |
   | `RBAC_SHOW_SQL` | `admins` |
   | `LEGACY_DOCS_INDEX` | **empty** |
   | `COPILOT_DB_HOST/PORT/NAME` | the database from Step 2 (from inside Docker use the container/host name, not `localhost`) |
   | `COPILOT_DB_USER` / `COPILOT_DB_PASSWORD` | `copilot_app` / Step 2.3 |
   | `COPILOT_RBAC_SECRET` | Step 2.4 |
   | `POSTGRES_HOST/PORT/DB/USER/PASSWORD` | same database, **`copilot_app`** login (never the website's own login) |
   | `RBAC_LOOKUP_USER` | `User_ID` of an active system admin (`select "User_ID","Role" from users where "Role" ilike '%admin%';`) |
   | `COPILOT_SERVICE_KEY` | new random value: `python -c "import secrets;print(secrets.token_urlsafe(48))"`. The developer runs it and pastes it; same value goes into the website backend config (Step 6) |
   | `BRAIN_URL` | `https://ai.dev.closemore.in/ai/finetuned/v1/chat/completions` |
   | `SQL_RAG_URL` | `https://ai.dev.closemore.in/ai/base/v1/chat/completions` (must not be empty) |
   | `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` | sent separately by the AI team (developer pastes them) |
   | `AWS_REGION` | `ap-south-1` |
   | `WEBSITE_DOCS_BUCKET` / `WEBSITE_DOCS_PREFIX` | `dev-closemore` / `integration-test/` |
   | `VECTOR_BUCKET` / `DOCS_INDEX` / `INDEX_NAME` | `vector-s3-bucket` / `closemore-docs-demo` / `closemore-docs-demo` |
   | `WEBSITE_JWT_*`, `DOCS_BUCKET`, `DOCS_PREFIX`, `CORS_ORIGINS` | empty |

3. Show the developer the list of setting **names** still empty (never values). Report.

---

## Step 4. Generate `backend/schema.json`

`schema.json` tells the model two things: **which tables/columns it may use**, and the **real category values**
(e.g. `Status: Open, Won, Lost`, the stage names). Without the values the model guesses (e.g. `Status = 'closed'`)
and answers wrongly. It is built in **two read-only runs**:

- **Run A (columns)** uses the `copilot_app` login, so it lists exactly what the Copilot may read. But
  `copilot_app` sees **0 rows** without a signed-in user (that is the security working), so it finds **no values**.
- **Run B (values only)** uses the database owner / superuser login of the **local copy**, only to read the values.
  Only `values` are taken from Run B, and only for columns that Run A listed.

```
cd backend
python -m pip install -r ../requirements.txt     # ask first; a virtual environment is preferred

# Run A: columns, with copilot_app (POSTGRES_* in .env)
python build_schema.py --apply                   # writes schema.json (old one kept as schema_old.json)

# Run B: values, with the superuser of the LOCAL copy, for this one command only (PowerShell).
# The developer types the password himself; do not write it into .env or any file.
$env:POSTGRES_USER = "<superuser>"; $env:POSTGRES_PASSWORD = Read-Host "superuser password"
python build_schema.py --out schema_values.json
Remove-Item Env:POSTGRES_USER, Env:POSTGRES_PASSWORD
```
(If the local database has no SSL and the connection fails, add `$env:PGSSLMODE = "disable"` before Run B and
remove it after.)

Then merge the values into `schema.json` with this one-off script. Save it **outside `COPILOT_DIR`** (e.g. a temp
folder) as `merge_values.py`, run it from `COPILOT_DIR/backend`, then delete it and `schema_values.json`:
```python
import json
s = json.load(open("schema.json", encoding="utf-8"))          # Run A: allowed tables/columns
v = json.load(open("schema_values.json", encoding="utf-8"))   # Run B: values
for table, info in s.items():
    vals = {c: x for c, x in ((v.get(table) or {}).get("values") or {}).items() if c in info["columns"]}
    if vals:
        info["values"] = vals
        print(table, "->", ", ".join(f"{c} ({len(x)})" for c, x in vals.items()))
    else:
        info.pop("values", None)
json.dump(s, open("schema.json", "w", encoding="utf-8"), indent=2, ensure_ascii=False)
print("tables:", ", ".join(s))
```
**Check:** in `schema.json`, `deals` → `"values"` → `Status` lists more than one value (e.g. `Open`, `Won`, `Lost`)
and `Current_Stage` lists the stages; **no table appears that was not in Run A**, and no password/secret/token
column appears. Report the tables and the values per column (category values only, they are not secrets).
Run both again whenever CRM tables or category values change, then restart the AI service.

---

## Step 5. Run the AI service

```
docker build -t closemore-copilot:1.0 .
docker run --name closemore-copilot --env-file .env -p 8000:8000 closemore-copilot:1.0
```
(Run from this folder. If the database is another Docker container, put both on the same Docker network and use
the container name as `COPILOT_DB_HOST` / `POSTGRES_HOST`.)

Checks:
- `GET http://localhost:8000/health` answers OK.
- `cd backend` then `python test_contract.py` must show **6/6 passed**.
- Run **one** copy only (chat memory lives in that process).
Report.

---

## Step 6. Website backend: 4 proxy endpoints + 2 document hooks

Use the website backend's own language, framework, router, config and HTTP client (from Step 1).
Config values to add to the **website's** config (not hard-coded): `COPILOT_URL` (e.g. `http://localhost:8000`)
and `COPILOT_SERVICE_KEY` (same value as the AI `.env`).

| Website endpoint / moment | Calls | Headers | Body |
|---|---|---|---|
| `POST /api/copilot/ask` (from the widget) | `POST {COPILOT_URL}/v1/ask` | `X-Copilot-Service-Key`, `X-Copilot-User-Id` | as received: `{question, session_id, client_request_id}` |
| `POST /api/copilot/feedback` (from the widget) | `POST {COPILOT_URL}/v1/feedback` | same two | as received |
| `POST /api/copilot/stop` (Stop button, Update 2) | `POST {COPILOT_URL}/v1/stop` | same two | as received: `{client_request_id}` |
| `POST /api/copilot/question-deleted` (Update 2) | `POST {COPILOT_URL}/v1/question-deleted` | same two | as received |
| after a PDF is saved in S3 | `POST {COPILOT_URL}/internal/index` | `X-Copilot-Service-Key` only | `{doc_id, owner_user_id, filename, region, s3_key}` |
| after a PDF is deleted | `POST {COPILOT_URL}/internal/remove` | `X-Copilot-Service-Key` only | `{doc_id, requested_by_user_id}` |

**Rules for the four proxy endpoints (all required):**
1. Logged-in users only; if not logged in, answer `401 {"detail":"Please log in again."}` without calling the AI.
2. `X-Copilot-User-Id` = the user's `users."User_ID"` **from the website's own server-side session/token**.
   Never from the request body, query or browser headers. Ignore any `X-Copilot-*` header the browser sends.
3. Send only `Content-Type: application/json` + the two headers. Do not forward the browser's cookies.
4. Return the AI's **status code and JSON body unchanged, errors too** (make the HTTP client not throw on 4xx/5xx).
5. Timeout **150 s**; on timeout or connection error return `504 {"detail":"The assistant is not available right now."}`.
6. Rate limit per user on `/ask` (e.g. 10 per minute) → `429 {"detail":"Too many questions. Please wait a minute."}`.
   No rate limit on `/stop`.
7. If the framework checks CSRF tokens, exempt these routes (JSON only, same site; check `Origin` is the own site).

**Document hooks:**
- Store test PDFs under `integration-test/` in bucket `dev-closemore`; `s3_key` must start with that folder.
- `doc_id` = the website's own document id, **prefixed with `int-`** (e.g. `int-123`) during testing.
- `region` = the region from the website's database (or `System` for all regions), never from the browser.
- Call the hooks from the backend after the upload/delete succeeded; a failure must not break the website's own
  upload (log it).
- If the website has no document upload yet, skip the hooks and report it.

Example (Node/Express; adapt to the real stack):
```js
app.post("/api/copilot/ask", requireLogin, async (req, res) => {
  try {
    const r = await fetch(`${process.env.COPILOT_URL}/v1/ask`, {
      method: "POST",
      headers: { "Content-Type": "application/json",
        "X-Copilot-Service-Key": process.env.COPILOT_SERVICE_KEY,
        "X-Copilot-User-Id": req.session.userId },          // from the website's login
      // Forward the WHOLE body (question, session_id, client_request_id). Without client_request_id the
      // Stop button cannot stop the question on the AI side.
      body: JSON.stringify(req.body),
      signal: AbortSignal.timeout(150_000),
    });
    res.status(r.status).type("application/json").send(await r.text());
  } catch {
    res.status(504).json({ detail: "The assistant is not available right now." });
  }
});
```
The same handler serves `/feedback`, `/stop` and `/question-deleted`: only the two paths change
(`/api/copilot/<name>` → `${COPILOT_URL}/v1/<name>`).

**Checks** (with a real logged-in cookie): see `docs/WEBSITE_FRONTEND_GUIDE.md` §2.3 (normal question → 200;
no login → 401, also on `/stop` and `/question-deleted`; unknown `request_id` on feedback → 404, not 500). Report.

---

## Step 7. Add the Cleo widget to the website

1. Build it (in this folder):
   ```
   cd frontend
   npm install
   npm run build:widget        # creates dist-widget/closemore-copilot.js
   ```
   Do not create `.env.local` with mock settings for this build.
2. Copy `dist-widget/closemore-copilot.js` into the website's static files, e.g. `/copilot/closemore-copilot.js`.
3. Add this tag to the **shared layout of the logged-in pages only**. **Not** on login, sign-up or
   password-reset pages:
   ```html
   <script src="/copilot/closemore-copilot.js" data-api-base="/api/copilot" defer></script>
   ```
   For a single-page app: load it only when the user is logged in (e.g. in the authenticated layout component).
4. **On logout** call `window.CloseMoreCopilot?.reset();` before/while logging out.
5. If the website uses a Content Security Policy, apply `docs/WIDGET_INTEGRATION.md` §4.
6. Report: which files changed.

---

## Step 8. End-to-end test

- [ ] Logged in: Cleo's face is bottom-right on every page after login; not on the login page.
- [ ] Ask "show my deals" as a **sales rep**, a **sales admin** and a **system admin**: each sees only what they
      should (`docs/DATABASE_HANDOFF.md` §3).
- [ ] Ask "how many deals were won this year": a number, not an error.
- [ ] Upload a test PDF (if hooks exist) → after ~1 minute, ask about its content → answer with a source, only for
      users of that region.
- [ ] Log out → Cleo disappears; logging in as another user shows an empty chat.
- [ ] Browser DevTools → Network: no call goes to the AI service directly; no key or user id is sent by the browser.
- [ ] `python backend/test_contract.py` → 6/6.

**Final report for the AI team** (the developer sends it): the website stack and login method, what was changed
(file list), the results of each check above, and any error messages (no secrets).

---

## If something goes wrong

**First run the self-test** (read only, prints no secrets). It checks settings, database and security, `schema.json`,
model servers, AWS, the AI service and the website proxy, and says for each failure **why** and **how to fix it**:
```
docker cp backend/copilot_selftest.py closemore-copilot:/app/
docker exec -it closemore-copilot python copilot_selftest.py --user <a real User_ID>
python backend/copilot_selftest.py --quick --site <website url> --cookie "<logged-in cookie from DevTools>"
```
The first two lines test the AI side from inside its container. The third (from the developer's machine) tests the
website proxy too. Fix failures from the top down: an early failure (e.g. database) often causes the later ones.
It writes `selftest_report.txt` (no secrets): send it to the AI team if something is still unclear.

| Symptom | Likely cause |
|---|---|
| `public.deals is missing or has row level security off` | wrong / empty database, or not a copy of live (Step 2.1) |
| every question → "Please log in again." | proxy sends no / wrong `X-Copilot-User-Id`, or `COPILOT_SERVICE_KEY` differs between website and AI `.env` |
| "The assistant is not available right now." | AI service not running / not reachable from the website backend, or timeout |
| CRM questions fail, chat works | `SQL_RAG_URL` empty, or database settings wrong (`/health` shows it) |
| users see no data | `COPILOT_RBAC_SECRET` does not equal `select secret from rbac.app_secret;` |
| document never appears | hook not called, `s3_key` outside `integration-test/`, or AWS key missing |

Anything else: stop and report the exact error to the AI team.
