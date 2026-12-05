# Cleo Update 2 + 3: what to do (about 45 minutes)

Both updates in one go. If you already did Update 2, do only the steps marked **(3)**.

## What is new

**Update 2: for users, right away**
- **Stop button.** While Cleo is answering, the send button turns into Stop. A stopped question gets a small 🗑 to
  remove it.
- **Row detail card.** Click any row in an answer table to see all its details in a card.
- **Ref code.** When an answer fails, the user sees a short code like `Ref: 313a1f59`. They send it to us, and we
  find the exact log.
- **Faster.** Up to 4 questions are answered at the same time. Questions that need both CRM data and documents run
  both parts at once.
- **Logs in S3** (`dev-closemore/copilot-logs/prod/`), every 20 minutes. They are deleted automatically after
  40 days.

**Update 3: deal documents, backend only**
- Everything needed for **PDFs attached to a deal** is ready: database rules, storage, API. Nothing changes on the
  website until you build a screen for it. That is your choice, now or later.
- **Locked** by default: only people who can see the deal see the PDF. **Unlocked**: everyone in the deal's region
  sees the file, but not the deal.
- A 5-minute link to open a PDF. Cleo uses these PDFs in answers with the same rules.
- **Deleting a deal deletes its documents.** You don't have to do anything for that.
- Details: `docs/DEAL_DOCUMENTS_API.md`.

## Your steps

**1. Get the updates**
```
git pull origin integration
```
Your `backend/website_connector.py` and `.env` are not touched. No new Python packages.

**2. (3) Database: run the migration again**

`db/prod_migration.sql` is safe to run again. It adds 2 columns to `copilot_documents` and the rules for deal
documents. Existing documents and the main app's tables are not changed. Passwords and the signing secret stay the
same. Run it on a copy first, the same way as the first time (`docs/DATABASE_HANDOFF.md`), then on
`closemore_next`:
```
psql -h <host> -p <port> -U <superuser> -d <database> -v ON_ERROR_STOP=1 -f db/prod_migration.sql
```

**3. Website backend: add 2 routes, check `/ask`** (copy your `/feedback` route; it works the same way)

| New route on your site | Forwards to the AI |
|---|---|
| `POST /api/copilot/stop` | `POST {COPILOT_URL}/v1/stop` |
| `POST /api/copilot/question-deleted` | `POST {COPILOT_URL}/v1/question-deleted` |

Use the same login check and the same two headers (`X-Copilot-Service-Key`, `X-Copilot-User-Id`). Pass the body
and the status through unchanged. Don't put a rate limit on `/stop`.

Your `/ask` route must forward the **whole** body. The widget now also sends `client_request_id`:
```js
body: JSON.stringify(req.body)          // right
body: JSON.stringify({ question: req.body.question, session_id: req.body.session_id })   // wrong: Stop won't work
```

**4. AWS: one policy for the AI's key** (logs + deal documents)
```json
[
  { "Effect": "Allow", "Action": "s3:PutObject",
    "Resource": "arn:aws:s3:::dev-closemore/copilot-logs/*" },
  { "Effect": "Allow", "Action": ["s3:PutObject", "s3:GetObject", "s3:DeleteObject"],
    "Resource": "arn:aws:s3:::dev-closemore/copilot-docs/prod/deals/*" }
]
```
The 40-day auto-delete rule for logs is already set on the bucket.

**5. Restart the AI service**

Rebuild the Docker image and restart the container, the same way you started it the first time.

**6. Rebuild the widget and replace the file**
```
cd frontend
npm install
npm run build:widget
```
Copy the new `frontend/dist-widget/closemore-copilot.js` over the old one on your website. The `<script>` tag
stays the same.

**7. Run the self-test**
```
docker cp backend/copilot_selftest.py <container>:/app/
docker exec <container> python copilot_selftest.py --quick --log-write-test --deal-docs-write-test
python backend/copilot_selftest.py --quick --site <your website backend url>
```
Everything should be OK. In particular:
- `deal documents rules applied (Update 3)`
- `AI may write logs to S3`
- `AI may store deal documents`
- `deal documents routes exist`
- in section 7, `/stop` and `/question-deleted` must answer 401 when not logged in. A 404 means step 3 is missing.

**8. Try it on your dev site**
- Ask a question and click **Stop** while Cleo is thinking. The question is marked as stopped and the 🗑 appears.
- Click a row in a table. The card opens.

## Later, only if you build a deal documents screen

- Add website routes that forward to `/v1/deals/...` and `/v1/documents/...` with the same two headers. Examples
  are in `docs/DEAL_DOCUMENTS_API.md`.
- Your web server must accept 20 MB uploads on that route. nginx's default is 1 MB.
- Show the padlock button only when `can_lock` is `true`. Before unlocking, ask the user to confirm.

## Good to know

- **On your laptop**, add these 2 lines to the AI's `.env`, so test questions and files don't go into the
  production folders:
  ```
  LOG_S3_BUCKET=
  DEAL_DOCS_PREFIX=copilot-docs/dev/deals/
  ```
- All other settings have defaults in the code. You only need a `.env` line to change one (see `.env.example`).
- If the 2 routes from step 3 are missing, Cleo still works. But Stop only stops the screen, and the AI finishes
  the question in the background.

Claude Code can do steps 2 to 7 for you: type *"Find CLAUDE_CODE_SETUP_TASK.md and do the Update 2 + 3 part."*
It changes only a local copy of the database; the shared database stays your step.

Questions: ask the AI team.
