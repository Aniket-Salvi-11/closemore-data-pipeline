# Deal documents API (Update 3)

PDFs that belong to **one deal**, such as a proposal, a contract or the price list for that customer. The AI stores
the file, reads it for search, and applies the access rules in the database. **No screen comes with it.** You
decide if and when the website gets one.

## Who sees what

| | Who sees it |
|---|---|
| **Locked** deal document (the default) | Only people who can see the deal: the owner, the deal team, admins of the deal's region, system admins. The same rule as the deal itself. |
| **Unlocked** deal document | Everyone in the deal's region, like a general document. People who cannot see the deal see only the file: `deal_id` and `deal_name` are `null` for them. |
| General documents (`/internal/index`) | Unchanged: everyone in the document's region. |

- **Upload:** anyone who can see the deal. The document's region is the deal's region.
- **Lock / unlock:** the uploader, the deal owner, a sales admin or executive who can see the deal, or a system
  admin. `can_lock` in each item says whether the current user may do it, so you know when to show the button.
- **Delete:** the uploader or a system admin, the same rule as other documents. Deleting the deal deletes its
  documents too (see the end of this page).
- **Logged:** every upload, view, lock switch and delete goes into the audit log.
- **In the chat:** Cleo uses deal documents like any other document, with the same rules. When a question names a
  deal, that deal's documents are searched first.

## How to call it

Call it **server to server**, exactly like `/v1/ask`: from your website backend, with the same two headers.

```
X-Copilot-Service-Key: <COPILOT_SERVICE_KEY>
X-Copilot-User-Id:     <users."User_ID" of the logged-in user, from YOUR session>
```

Every path also works without `/v1`. A user who is not logged in gets `401`. A deal or document the user may not
see gets `404`, so the AI never confirms that it exists.

| Method and path | What it does |
|---|---|
| `GET /v1/deals/by-name?name=ZARA%20-%20Deal` | `{deal_id, deal_name}` of the one visible deal with this name (any case, extra spaces ignored). `404` none, `409` several. Only needed if your screen knows the name but not the id. |
| `POST /v1/deals/{deal_id}/documents` | Upload. Multipart form: `file` (PDF, max 20 MB), optional `locked` (`true`/`false`, default `true`). `201` + document item, `status: "processing"`. |
| `GET /v1/deals/{deal_id}/documents` | That deal's documents this user may see, newest first. |
| `GET /v1/documents/{doc_id}/view` | `{url, expires_in: 300}`: a link that opens the PDF for 5 minutes. Deal documents only. |
| `PATCH /v1/documents/{doc_id}/lock` | JSON `{"locked": true}` or `{"locked": false}`. `200` + the updated item. |
| `DELETE /v1/deals/{deal_id}/documents/{doc_id}` | Removes the file, the search data and the row. `204`. |

### Document item

```json
{
  "doc_id": "6f1c…",            "filename": "Proposal.pdf",
  "region": "Indore",           "owner_id": "u-…",            "owner_name": "Priya Sharma",
  "size": 182044,               "uploaded_at": "2026-12-05T10:00:00+00:00",
  "status": "processing",       "status_detail": null,
  "can_delete": true,
  "deal_id": "d-…",             "deal_name": "ZARA - Deal",
  "locked": true,               "can_lock": true
}
```

- `status`: `processing` → `ready` (Cleo can use it) or `failed` (`status_detail` says why, e.g. a scanned PDF
  with no text). A small PDF takes a few seconds. Ask for the list again every few seconds while one is
  `processing`.
- `deal_id`, `deal_name`, `locked` are `null` when the user cannot see the deal (only possible for unlocked ones).

### Errors

| Code | When |
|---|---|
| `400` | locking a general document |
| `401` | not logged in (missing or wrong service key / user id) |
| `403` | not allowed to lock/unlock or delete this document |
| `404` | deal or document not found, or not visible to this user |
| `409` | `by-name`: several visible deals have this name |
| `413` / `415` | larger than 20 MB / not a PDF |
| `422` | missing file, or `locked` is not true/false |
| `503` | the view link could not be made (S3 problem) |

## Forwarding from your website (only when you build the screen)

```js
// upload: forward the multipart body as it is (do not parse it), with the two headers
router.post("/api/copilot/deals/:dealId/documents", requireLogin, async (req, res) => {
  const r = await fetch(`${COPILOT_URL}/v1/deals/${encodeURIComponent(req.params.dealId)}/documents`, {
    method: "POST",
    headers: { "X-Copilot-Service-Key": KEY, "X-Copilot-User-Id": req.session.userId,
               "Content-Type": req.headers["content-type"] },
    body: req, duplex: "half",
  });
  res.status(r.status).send(await r.text());
});
```

- The other routes are forwarded the same way, like `/feedback`.
- **The view link:** open it in a new tab. Don't save it: it stops working after 5 minutes.
- **Upload size:** your web server must accept 20 MB bodies on the upload route. nginx's default is 1 MB:
  `client_max_body_size 21m;`.

## Where things are stored

| What | Where |
|---|---|
| PDF | `s3://dev-closemore/copilot-docs/prod/deals/<deal_id>/<doc_id>.pdf` (change with `DEAL_DOCS_BUCKET` / `DEAL_DOCS_PREFIX`) |
| Search data | the same vector index as the other documents (`DOCS_INDEX`) |
| Rules and list | table `copilot_documents` (columns `Deal_ID`, `Locked`), `db/prod_migration.sql` section 5 |

**If a deal is deleted in the CRM, its documents are deleted too.** At once, nobody can see or open them any
more, and Cleo stops using them. Within 20 minutes, the AI deletes the PDF, the search data and the row
(`DEAL_CLEANUP_MINUTES`). Every removal goes into the audit log. You don't need to do anything when a deal is
deleted: no call, no foreign key, and no trigger on your `deals` table.

`DEAL_DOCUMENTS=off` in the AI's `.env` switches all these routes and the clean-up off.
