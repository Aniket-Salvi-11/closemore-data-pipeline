# Cleo Update 2: what to do (about 30 minutes)

> **Not done yet? Use `UPDATE_2_AND_3_FOR_MAIN_DEVELOPER.md` instead.** It has these steps and Update 3 together.

## What is new for users

- **Stop button.** While Cleo is answering, the send button turns into Stop. A stopped question gets a small 🗑 to
  remove it from the chat.
- **Row detail card.** Click any row in an answer table to see all its details in a card.
- **Ref code.** When an answer fails, the user sees a short code, e.g. `Ref: 313a1f59`. They send it to us, and we
  find the exact log.
- **Faster.** Up to 4 questions are answered at the same time (before: one at a time). Questions that need both
  CRM data and documents run both parts at once.
- **Logs are saved in S3** (`dev-closemore/copilot-logs/prod/`) every 20 minutes and deleted automatically after
  40 days.

## Your steps

**1. Get the update**
```
git pull origin integration
```
Your `backend/website_connector.py` and `.env` are not touched. No new Python packages. No database change.

**2. Website backend: add 2 routes** (copy your `/feedback` route; it works the same way)

| New route on your site | Forwards to the AI |
|---|---|
| `POST /api/copilot/stop` | `POST {COPILOT_URL}/v1/stop` |
| `POST /api/copilot/question-deleted` | `POST {COPILOT_URL}/v1/question-deleted` |

Same login check, same two headers (`X-Copilot-Service-Key`, `X-Copilot-User-Id`), body and status passed
through unchanged. No rate limit on `/stop`.

**3. Website backend: check your `/ask` route**

It must forward the **whole** request body. The widget now also sends `client_request_id`.

```js
body: JSON.stringify(req.body)          // right
body: JSON.stringify({ question: req.body.question, session_id: req.body.session_id })   // wrong: Stop won't work
```

**4. Restart the AI service**

Rebuild the Docker image and restart the container, the same way you started it the first time.

**5. Rebuild the widget and replace the file**
```
cd frontend
npm install
npm run build:widget
```
Copy the new `frontend/dist-widget/closemore-copilot.js` over the old one on your website. The `<script>` tag
stays the same.

**6. AWS (only if the self-test in step 7 says so)**

The AI's AWS key needs permission to write logs:
```json
{ "Effect": "Allow", "Action": "s3:PutObject", "Resource": "arn:aws:s3:::dev-closemore/copilot-logs/*" }
```
The 40-day auto-delete rule is already set on the bucket by the AI team.

**7. Run the self-test**
```
docker cp backend/copilot_selftest.py <container>:/app/
docker exec <container> python copilot_selftest.py --quick --log-write-test
python backend/copilot_selftest.py --quick --site <your website backend url>
```
Everything should be OK. In section 7, the routes `/stop` and `/question-deleted` must answer 401 when not logged
in (404 means step 2 is missing).

**8. Try it on your dev site**
- Ask a question and click **Stop** while Cleo is thinking. The question is marked as stopped and the 🗑 appears.
- Click a row in a table. The card opens.

## Good to know

- **On your laptop**, add `LOG_S3_BUCKET=` (empty) to the AI's `.env`. Otherwise your test questions are uploaded
  to the production log folder.
- All other settings have defaults written in the code. You only need a `.env` line to change one (see
  `.env.example`, section "logs in S3 and speed").
- If the 2 routes are missing, Cleo still works, but Stop only stops the screen and the AI finishes the question
  in the background.

Claude Code can do steps 2 to 7 for you: type *"Find CLAUDE_CODE_SETUP_TASK.md and do the Update 2 part."*

Questions: ask the AI team.
