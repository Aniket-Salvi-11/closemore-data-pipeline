# Cleo logs: S3 upload + Log Viewer

For developers only. Purpose: find the exact log of a question that went wrong, days later, and collect real
questions for eval sets. Not for restoring chats.

## 1. Server side (already in the code)

- `log_uploader.py` copies the logs to S3 every 20 minutes and when the server stops.
- Every failed question and every 👍/👎 also goes into a small index, so searches are fast.
- The user sees a **Ref** (e.g. `Ref: 313a1f59`) under a failed answer and after 👎. They send you that code.

Settings in `.env` (the upload is off while `LOG_S3_BUCKET` is empty):

```
LOG_S3_BUCKET=dev-closemore
LOG_S3_PREFIX=copilot-logs/demo/        # production: copilot-logs/prod/
LOG_UPLOAD_MINUTES=20
# LOG_S3_KMS_KEY=arn:aws:kms:...         # optional, see step 4 below
```

Never put `LOG_S3_PREFIX` inside the documents folder (`DOCS_PREFIX`, e.g. `rbac-demo/`). The server refuses
to upload if you do.

Layout in S3:

```
copilot-logs/demo/2026/12/04/user=seed-u-1/session_...jsonl   full log of one chat session
copilot-logs/demo/index/errors/2026-12-04/<server>.jsonl      failed questions of that day
copilot-logs/demo/index/feedback/2026-12-04/<server>.jsonl    feedback of that day
copilot-logs/demo/server/2026-12-04/<server>.log              normal server log
copilot-access/demo/2026-12-04/...json                        who opened which log (written by the viewer)
```

The access history is kept outside `copilot-logs/` on purpose: the logs are deleted after 40 days, but the
record of who opened them is kept longer.

## 2. Run the Log Viewer

From the repo folder, with the venv active:

```
pip install "streamlit>=1.40"          # once
streamlit run tools/log_viewer/app.py
```

It opens `http://localhost:8501`, on your computer only.

- **Find a reported error:** paste the Ref and click Search.
- **One user on one day:** set the dates and the user id, then Search.
- **What went wrong this week:** tick "Errors only" or "👎 only".
- Pick a row to see its full readable log. Tick "Show the whole chat session" to see the questions before and after it.
- Download the list as CSV or JSON lines, for example to build an eval set from 👎 answers.
- **Access history tab:** who opened which log, and when. Filter by dates, developer or user, and download as CSV.
- Source "Local folder" reads the server's own `logs/` folder, which is useful before S3 is switched on.

Tests: `python tools/log_viewer/test_log_store.py`

## 3. AWS setup (one time, in the AWS console)

**a) Server's key** (the key in the server's `.env`) needs this permission:

```json
{ "Effect": "Allow", "Action": "s3:PutObject",
  "Resource": "arn:aws:s3:::dev-closemore/copilot-logs/*" }
```

**b) Each developer** gets their own IAM user, with MFA switched on, and this policy:

```json
[
  { "Effect": "Allow", "Action": "s3:ListBucket", "Resource": "arn:aws:s3:::dev-closemore",
    "Condition": { "StringLike": { "s3:prefix": ["copilot-logs/*", "copilot-access/*"] } } },
  { "Effect": "Allow", "Action": "s3:GetObject",
    "Resource": ["arn:aws:s3:::dev-closemore/copilot-logs/*", "arn:aws:s3:::dev-closemore/copilot-access/*"] },
  { "Effect": "Allow", "Action": "s3:PutObject", "Resource": "arn:aws:s3:::dev-closemore/copilot-access/*" }
]
```

These developers can read logs but cannot change or delete them. They can only add "I opened this" records.

**c) Auto-delete logs after 40 days** (S3, open the bucket, **Management**, **Create lifecycle rule**):
1. Name: `cleo-logs-40-days`. Choose **Limit the scope**, prefix `copilot-logs/`. Never leave the prefix
   empty: that would also delete the documents.
2. Tick **Expire current versions of objects**: 40 days.
3. Tick **Permanently delete noncurrent versions of objects**: 1 day. This matters when the bucket has
   **versioning on** (`dev-closemore` does). Every 20-minute upload of a growing session file keeps the
   previous copy as an old version, and without this they pile up.
4. Tick **Delete expired object delete markers or incomplete multipart uploads**, then **Incomplete
   multipart uploads**: 1 day.
5. Second rule `cleo-access-90-days`: prefix `copilot-access/`, expire after 90 days (old versions: 1 day).

S3 counts the 40 days from upload. Old logs uploaded on 2026-12-04 are deleted around 2027-01-13, whatever
their chat date.

## 4. Optional: your own encryption key (KMS)

Every log is always encrypted by S3 (AES-256). For stronger control:

1. Create a key in **KMS** (symmetric).
2. In the key policy, allow only the server's key (Encrypt, GenerateDataKey) and the developers (Decrypt).
3. Set `LOG_S3_KMS_KEY=<key ARN>` in the server's `.env`.

After that, even someone with full S3 access cannot read the logs without permission on that key.

## 5. Later (not built): user consent

Before a developer can open a user's logs, the user (or their company admin) approves a time-limited request
and can see each time their logs were opened. This needs the main website (notifications and an approval
screen), so it will be planned with the main developer.
