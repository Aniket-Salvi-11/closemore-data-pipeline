"""
copilot_docs.py  -  documents for the CloseMore AI Copilot (Phase 3)

Endpoints (see documents-api-contract.md):
    POST   /documents            multipart: file, region   -> 201 list item (+ owner_id, size)
    GET    /documents            documents this user may see
    GET    /documents/{doc_id}   one item (404 if unknown or not visible)
    DELETE /documents/{doc_id}   uploader or system admin  -> 204
  Deal documents (deal_router, always on unless DEAL_DOCUMENTS=off; also under /v1; docs/DEAL_DOCUMENTS_API.md):
    GET    /deals/by-name?name=...                  {deal_id, deal_name}: the one visible deal with that name (404/409)
    POST   /deals/{deal_id}/documents               multipart: file, locked (default true)  -> 201 list item
    GET    /deals/{deal_id}/documents               that deal's documents this user may see (404: deal not visible)
    DELETE /deals/{deal_id}/documents/{doc_id}      uploader or system admin  -> 204
    GET    /documents/{doc_id}/view                 {"url", "expires_in"}: a 5-minute link (deal documents only)
    PATCH  /documents/{doc_id}/lock                 {"locked": true|false}: uploader, deal owner, region admin, admin
  Locked deal document = only people who can see the deal; unlocked = a general document of the deal's region
  (people outside the deal see the file, never the deal: deal_id / deal_name are empty for them).

search(user, query_vector, top_k)  is what RAG retrieval calls instead of s3vectors.query_vectors:
    1. searches the demo index only in the user's regions (S3 Vectors metadata filter)
    2. re-checks every hit against the copilot_documents table under the user's identity (RLS)
    3. full-view users (system admin, sales admin with no region) also get the old region-less index

Storage
    PDF file : s3://DOCS_BUCKET/DOCS_PREFIX<region>/<owner_id>/<doc_id>.pdf
               s3://DEAL_DOCS_BUCKET/DEAL_DOCS_PREFIX<deal_id>/<doc_id>.pdf  (deal documents, stored by the Copilot)
    Vectors  : index DOCS_INDEX, keys "<doc_id>#<n>", metadata doc_id, owner_id, region, source_file, page, group, text
               (+ deal_id for deal documents; the padlock is NOT in the vectors: search re-checks the table)
    Status   : table copilot_documents in the demo database (survives restarts)
Chunking is pdf_chunker.chunk_pdf (the same code as process_s3_bucket.py).

.env (optional, defaults shown)
    DOCS_BUCKET=dev-closemore   DOCS_PREFIX=rbac-demo/   VECTOR_BUCKET=vector-s3-bucket
    DOCS_INDEX=closemore-docs-demo   LEGACY_DOCS_INDEX=closemore-docs   AWS_REGION=ap-south-1
    DEAL_DOCS_BUCKET=dev-closemore   DEAL_DOCS_PREFIX=copilot-docs/prod/deals/   (empty = these defaults)
"""
from __future__ import annotations

import logging
import os
import re
import tempfile
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar

import psycopg2
from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel

import copilot_rbac as rbac
import pdf_chunker

log = logging.getLogger("copilot.docs")

DOCS_BUCKET = os.getenv("DOCS_BUCKET", "dev-closemore")
DOCS_PREFIX = os.getenv("DOCS_PREFIX", "rbac-demo/")
VECTOR_BUCKET = os.getenv("VECTOR_BUCKET", "vector-s3-bucket")
DOCS_INDEX = os.getenv("DOCS_INDEX", "closemore-docs-demo")
LEGACY_INDEX = os.getenv("LEGACY_DOCS_INDEX", "closemore-docs")
AWS_REGION = os.getenv("AWS_REGION", "ap-south-1")
EMBED_MODEL_NAME = "all-MiniLM-L6-v2"
EMBED_DIMENSION = 384
MAX_BYTES = 20 * 1024 * 1024
# Deal documents are stored by the Copilot itself (the website has no upload for them). Separate names from
# DOCS_BUCKET / DOCS_PREFIX, which stay empty on the website integration; an empty value means the default.
DEAL_DOCS_BUCKET = os.getenv("DEAL_DOCS_BUCKET") or "dev-closemore"
DEAL_DOCS_PREFIX = os.getenv("DEAL_DOCS_PREFIX") or "copilot-docs/prod/deals/"
VIEW_LINK_SECONDS = 300                       # a "view" link to a PDF works for 5 minutes
_DEAL_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")

_state = {"embed": None, "s3": None, "s3vectors": None}
_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="doc-worker")


def configure(embed_model=None, s3=None, s3vectors=None):
    """Share objects the server already created (the embedding model, AWS clients)."""
    if embed_model is not None:
        _state["embed"] = embed_model
    if s3 is not None:
        _state["s3"] = s3
    if s3vectors is not None:
        _state["s3vectors"] = s3vectors


def _embed():
    if _state["embed"] is None:
        from sentence_transformers import SentenceTransformer
        _state["embed"] = SentenceTransformer(EMBED_MODEL_NAME)
    return _state["embed"]


def _s3():
    if _state["s3"] is None:
        import boto3
        _state["s3"] = boto3.client("s3", region_name=AWS_REGION)
    return _state["s3"]


def _s3v():
    if _state["s3vectors"] is None:
        import boto3
        _state["s3vectors"] = boto3.client("s3vectors", region_name=AWS_REGION)
    return _state["s3vectors"]


# ---------------------------------------------------------------- database (signed identity, like deals)

@contextmanager
def _tx(user_id, write=False):
    conn = psycopg2.connect(**rbac._db_kwargs())
    try:
        cur = conn.cursor()
        cur.execute("SET TRANSACTION READ WRITE" if write else "SET TRANSACTION READ ONLY")
        cur.execute("SET LOCAL app.current_user_id = %s", (user_id,))
        cur.execute("SET LOCAL app.current_user_sig = %s", (rbac.sign_user(user_id),))
        yield cur
        if write:
            conn.commit()
        else:
            conn.rollback()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# The deals join runs under the user's row-level security: a deal this user cannot see gives no name, and then
# the document is shown as a plain general document (no deal id, no padlock).
_ITEM_SQL = '''
    select d."Doc_ID", d."Filename", d."Region", d."Owner_ID",
           coalesce(nullif(btrim(coalesce(u."First_Name", '') || ' ' || coalesce(u."Last_Name", '')), ''), d."Owner_ID"),
           d."Size_Bytes", d."Status", d."Status_Detail", d."Uploaded_At",
           dl."Deal_ID", dl."Deal_Name", d."Locked",
           case when dl."Deal_ID" is not null then rbac.can_lock_doc(d."Doc_ID") else false end
      from copilot_documents d
      left join users u on u."User_ID" = d."Owner_ID"
      left join deals dl on dl."Deal_ID" = d."Deal_ID"
'''


def _item(row, user):
    (doc_id, filename, region, owner_id, owner_name, size, status, detail, uploaded,
     deal_id, deal_name, locked, can_lock) = row
    return {
        "doc_id": doc_id, "filename": filename, "region": region,
        "owner_id": owner_id, "owner_name": owner_name, "size": size,
        "status": status, "status_detail": detail if status == "failed" else None,
        "uploaded_at": uploaded.isoformat() if uploaded else None,
        "can_delete": owner_id == user.user_id or user.role in rbac.FULL_VIEW_ROLES,
        "deal_id": deal_id, "deal_name": deal_name,                 # None unless this user can see the deal
        "locked": bool(locked) if deal_id else None,                # padlock only on deal documents
        "can_lock": bool(can_lock),
    }


def _get_item(user, doc_id):
    with _tx(user.user_id) as cur:
        cur.execute(_ITEM_SQL + ' where d."Doc_ID" = %s', (doc_id,))
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Document not found.")
    return _item(row, user)


def _set_status(owner_id, doc_id, status, detail=None, chunk_count=0):
    try:
        with _tx(owner_id, write=True) as cur:
            cur.execute("select rbac.doc_set_status(%s, %s, %s, %s)", (doc_id, status, detail, chunk_count))
            return bool(cur.fetchone()[0])
    except Exception:  # noqa: BLE001
        log.exception(f"could not set status {status} for {doc_id}")
        return False


def _delete_vectors(doc_id, count):
    keys = [f"{doc_id}#{i}" for i in range(count or 0)]
    for i in range(0, len(keys), 500):
        try:
            _s3v().delete_vectors(vectorBucketName=VECTOR_BUCKET, indexName=DOCS_INDEX, keys=keys[i:i + 500])
        except Exception:  # noqa: BLE001
            log.exception(f"could not delete vectors of {doc_id}")


def _canon_region(region):
    """The database's spelling of a region (rbac.canon_region_one): ' east ', 'EAST' -> 'East'; 'latam' -> 'LATAM'."""
    r = (region or "").strip()
    if not r:
        return None
    if r.lower() == "latam":
        return "LATAM"
    return re.sub(r"[A-Za-z0-9]+", lambda m: m.group(0)[:1].upper() + m.group(0)[1:], r.lower())


def _region_filter(user):
    """Spellings to match in the vector metadata: the user's own and the database's ('EAST' and 'East'). S3 Vectors
    compares exactly; who may really see a document is decided afterwards by the database."""
    return sorted({r.strip() for r in user.regions if r.strip()} | {_canon_region(r) for r in user.regions} - {None})


# ---------------------------------------------------------------- background processing

def _process(owner_id, doc_id, filename, region, data, deal_id=None):
    """Chunk -> embed -> store vectors -> mark ready. Runs in the background worker."""
    written, path = 0, None
    try:
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
            f.write(data)
            path = f.name
        try:
            chunks = pdf_chunker.chunk_pdf(path)
        except Exception as e:  # noqa: BLE001
            raise ValueError("The PDF could not be read.") from e
        chunks = [c for c in chunks if (c.get("text") or "").strip()]
        if not chunks:
            raise ValueError("No readable text was found in the PDF.")
        embeddings = _embed().encode([c["text"] for c in chunks], normalize_embeddings=True)
        vectors = [{
            "key": f"{doc_id}#{i}",
            "data": {"float32": [float(x) for x in emb]},
            "metadata": {
                "doc_id": doc_id, "owner_id": owner_id, "region": _canon_region(region) or region,
                "source_file": filename, "page": c["page"],
                "group": (c.get("group") or "")[:500], "text": c["text"][:2000],
                **({"deal_id": deal_id} if deal_id else {}),
            },
        } for i, (c, emb) in enumerate(zip(chunks, embeddings))]
        for i in range(0, len(vectors), 500):
            batch = vectors[i:i + 500]
            _s3v().put_vectors(vectorBucketName=VECTOR_BUCKET, indexName=DOCS_INDEX, vectors=batch)
            written = i + len(batch)
        if not _set_status(owner_id, doc_id, "ready", None, len(vectors)):
            _delete_vectors(doc_id, len(vectors))          # deleted while it was processing
        log.info(f"document {doc_id} ready ({len(vectors)} chunks)")
    except Exception as e:  # noqa: BLE001
        log.exception(f"document {doc_id} failed")
        _delete_vectors(doc_id, written)
        detail = str(e) if isinstance(e, ValueError) else "Processing failed."
        _set_status(owner_id, doc_id, "failed", detail, 0)
    finally:
        if path:
            try:
                os.unlink(path)
            except OSError:
                pass


# ---------------------------------------------------------------- RAG search

# Deals the current question names, so their documents come first. The server sets a callable per request
# (set_focus); it is only called when a document search really runs, and at most once per request.
_focus: ContextVar = ContextVar("doc_focus", default=None)


def set_focus(deal_ids_fn):
    """deal_ids_fn() -> deal ids named in the current question (may be slow: called lazily, once)."""
    _focus.set({"fn": deal_ids_fn, "ids": None})


def _focus_deal_ids():
    f = _focus.get()
    if not f:
        return []
    if f["ids"] is None:
        try:
            f["ids"] = [str(i) for i in (f["fn"]() or []) if i][:5]
        except Exception:  # noqa: BLE001
            log.exception("could not find the deals named in the question")
            f["ids"] = []
    return f["ids"]


def _query_visible(user, query_vector, top_k, deal_ids=None):
    """One search in the demo index (region filter for non-full-view users, optional deal filter), then the second
    check: only documents the database shows this user (row-level security: region rule or deal padlock)."""
    kw = dict(vectorBucketName=VECTOR_BUCKET, indexName=DOCS_INDEX, queryVector={"float32": list(query_vector)},
              topK=min(30, top_k * 2), returnMetadata=True, returnDistance=True)   # extra room: some hits are dropped
    flt = []
    if not user.is_full_view:
        flt.append({"region": {"$in": _region_filter(user)}})
    if deal_ids:
        flt.append({"deal_id": {"$in": list(deal_ids)}})
    if flt:
        kw["filter"] = flt[0] if len(flt) == 1 else {"$and": flt}
    try:
        found = _s3v().query_vectors(**kw).get("vectors", [])
    except Exception:  # noqa: BLE001
        log.exception("demo document search failed")
        return []
    ids = sorted({(h.get("metadata") or {}).get("doc_id") for h in found} - {None})
    visible = set()
    if ids:
        with _tx(user.user_id) as cur:     # second check: the database decides, under RLS
            cur.execute('select "Doc_ID" from copilot_documents where "Doc_ID" = any(%s) and "Status" = %s',
                        (ids, "ready"))
            visible = {r[0] for r in cur.fetchall()}
    return [h for h in found if (h.get("metadata") or {}).get("doc_id") in visible]


def _by_distance(hits):
    return sorted(hits, key=lambda h: h.get("distance") if h.get("distance") is not None else 9)


def search(user, query_vector, top_k):
    """Chunks this user may see, nearest first, in the s3vectors query_vectors hit format.
    When the question names deals (set_focus), the documents of those deals come first, then the rest."""
    if user is None:
        return []
    first, hits = [], []
    if user.is_full_view or user.regions:
        deal_ids = _focus_deal_ids()
        if deal_ids:
            first = _by_distance(_query_visible(user, query_vector, top_k, deal_ids))[:top_k]
        taken = {h.get("key") for h in first}
        hits += [h for h in _query_visible(user, query_vector, top_k) if h.get("key") not in taken]
    if user.is_full_view and LEGACY_INDEX:
        try:
            hits += _s3v().query_vectors(
                vectorBucketName=VECTOR_BUCKET, indexName=LEGACY_INDEX, queryVector={"float32": list(query_vector)},
                topK=top_k, returnMetadata=True, returnDistance=True).get("vectors", [])
        except Exception:  # noqa: BLE001
            log.exception("legacy document search failed")
    return (first + _by_distance(hits))[:top_k]


# ---------------------------------------------------------------- routes

router = APIRouter()


def _read_pdf(file):
    """(filename, bytes) of an uploaded PDF, or an HTTP error (not a PDF, empty, over 20 MB)."""
    filename = os.path.basename((file.filename or "").replace("\\", "/"))[:200] or "document.pdf"
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=415, detail="Only PDF files are accepted.")
    data = file.file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(status_code=413, detail="The file is larger than 20 MB.")
    if not data:
        raise HTTPException(status_code=400, detail="The file is empty.")
    if not data.startswith(b"%PDF-"):
        raise HTTPException(status_code=415, detail="Only PDF files are accepted.")
    return filename, data


def _store(user, doc_id, s3_key, data, metadata, bucket=None):
    """Puts the PDF in S3. False (and the document marked failed) if that did not work."""
    try:
        _s3().put_object(Bucket=bucket or DOCS_BUCKET, Key=s3_key, Body=data, ContentType="application/pdf", Metadata=metadata)
        return True
    except Exception:  # noqa: BLE001
        log.exception(f"S3 upload failed for {doc_id}")
        _set_status(user.user_id, doc_id, "failed", "The file could not be stored.", 0)
        return False


@router.post("/documents", status_code=201)
def upload(file: UploadFile = File(...), region: str = Form(...),
           user: rbac.CurrentUser = Depends(rbac.get_current_user)):
    filename, data = _read_pdf(file)

    wanted = (region or "").strip().lower()
    allowed = {r.lower(): r for r in rbac.upload_regions(user)}
    if not wanted:
        raise HTTPException(status_code=400, detail="A region is required.")
    if wanted not in allowed:
        raise HTTPException(status_code=403, detail="You cannot upload into that region.")
    region = allowed[wanted]

    doc_id = str(uuid.uuid4())
    s3_key = f"{DOCS_PREFIX}{region}/{user.user_id}/{doc_id}.pdf"
    try:
        with _tx(user.user_id, write=True) as cur:
            cur.execute("select rbac.doc_create(%s, %s, %s, %s, %s)", (doc_id, filename, region, len(data), s3_key))
    except psycopg2.errors.InsufficientPrivilege:
        raise HTTPException(status_code=403, detail="You cannot upload into that region.")

    if not _store(user, doc_id, s3_key, data, {"doc_id": doc_id, "owner_id": user.user_id, "region": region}):
        return _get_item(user, doc_id)

    _worker.submit(_process, user.user_id, doc_id, filename, region, data)
    rbac.audit(event="document_upload", user_id=user.user_id, role=user.role, doc_id=doc_id,
               region=region, filename=filename, size=len(data))
    return _get_item(user, doc_id)


@router.get("/documents")
def list_documents(user: rbac.CurrentUser = Depends(rbac.get_current_user)):
    with _tx(user.user_id) as cur:
        cur.execute(_ITEM_SQL + ' order by d."Uploaded_At" desc')
        rows = cur.fetchall()
    return [_item(r, user) for r in rows]


@router.get("/documents/{doc_id}")
def get_document(doc_id: str, user: rbac.CurrentUser = Depends(rbac.get_current_user)):
    return _get_item(user, doc_id)


@router.delete("/documents/{doc_id}", status_code=204)
def delete_document(doc_id: str, user: rbac.CurrentUser = Depends(rbac.get_current_user)):
    try:
        with _tx(user.user_id, write=True) as cur:
            cur.execute("select * from rbac.doc_delete(%s)", (doc_id,))
            s3_key, chunk_count, _status = cur.fetchone()
    except psycopg2.errors.NoDataFound:
        raise HTTPException(status_code=404, detail="Document not found.")
    except psycopg2.errors.InsufficientPrivilege:
        raise HTTPException(status_code=403, detail="Only the uploader or a system admin can delete this document.")
    _delete_vectors(doc_id, chunk_count)      # a document still processing is cleaned up by its worker
    if s3_key:
        try:
            _s3().delete_object(Bucket=DOCS_BUCKET, Key=s3_key)
        except Exception:  # noqa: BLE001
            log.exception(f"could not delete s3://{DOCS_BUCKET}/{s3_key}")
    rbac.audit(event="document_delete", user_id=user.user_id, role=user.role, doc_id=doc_id)
    return Response(status_code=204)


# ---------------------------------------------------------------- website uploads (called through website_connector.py)
# The website stores the PDF in its own S3 bucket and calls POST /internal/index. The same rules as an upload in the
# Copilot apply, checked by the same functions: the owner must be an active user who may upload into that region
# (rbac.upload_regions + rbac.doc_create under the owner's own database identity).

def index_from_s3(doc_id, owner_id, filename, region, bucket, key, allowed_prefix=""):
    doc_id, owner_id, key = (doc_id or "").strip(), (owner_id or "").strip(), (key or "").strip()
    filename = os.path.basename((filename or "").replace("\\", "/"))[:200] or "document.pdf"
    if not doc_id or len(doc_id) > 128:
        raise HTTPException(status_code=400, detail="A doc_id of at most 128 characters is required.")
    if not bucket:
        raise HTTPException(status_code=503, detail="WEBSITE_DOCS_BUCKET is not configured.")
    if not key or ".." in key.split("/") or not key.startswith(allowed_prefix or ""):
        raise HTTPException(status_code=400, detail="The file must be inside the website's documents folder.")
    user = rbac.load_user(owner_id)
    if not user:
        raise HTTPException(status_code=404, detail="Unknown or inactive owner.")
    allowed = {r.lower(): r for r in rbac.upload_regions(user)}
    wanted = (region or "").strip().lower()
    if wanted not in allowed:
        raise HTTPException(status_code=403, detail="The owner cannot upload into that region.")
    region = allowed[wanted]

    try:
        obj = _s3().get_object(Bucket=bucket, Key=key)
        if int(obj.get("ContentLength") or 0) > MAX_BYTES:
            raise HTTPException(status_code=413, detail="The file is larger than 20 MB.")
        data = obj["Body"].read(MAX_BYTES + 1)
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001
        log.exception(f"could not read s3://{bucket}/{key}")
        raise HTTPException(status_code=404, detail="The file could not be read from S3.")
    if len(data) > MAX_BYTES:
        raise HTTPException(status_code=413, detail="The file is larger than 20 MB.")
    if not data.startswith(b"%PDF-"):
        raise HTTPException(status_code=415, detail="Only PDF files are accepted.")

    try:
        with _tx(user.user_id, write=True) as cur:
            cur.execute("select rbac.doc_create(%s, %s, %s, %s, %s)", (doc_id, filename, region, len(data), key))
    except psycopg2.errors.UniqueViolation:
        raise HTTPException(status_code=409, detail="This doc_id is already indexed. Remove it first to re-index.")
    except psycopg2.errors.InsufficientPrivilege:
        raise HTTPException(status_code=403, detail="The owner cannot upload into that region.")

    _worker.submit(_process, user.user_id, doc_id, filename, region, data)
    rbac.audit(event="document_index", user_id=user.user_id, role=user.role, doc_id=doc_id,
               region=region, filename=filename, size=len(data), source="website")
    return {"doc_id": doc_id, "status": "processing"}


def remove_indexed(doc_id, user_id):
    """Remove a website document from search. The PDF stays in the website's bucket (the website owns it)."""
    user = rbac.load_user((user_id or "").strip())
    if not user:
        raise HTTPException(status_code=404, detail="Unknown or inactive user.")
    try:
        with _tx(user.user_id, write=True) as cur:
            cur.execute("select * from rbac.doc_delete(%s)", ((doc_id or "").strip(),))
            _s3_key, chunk_count, _status = cur.fetchone()
    except psycopg2.errors.NoDataFound:
        raise HTTPException(status_code=404, detail="Document not found.")
    except psycopg2.errors.InsufficientPrivilege:
        raise HTTPException(status_code=403, detail="Only the uploader or a system admin can remove this document.")
    _delete_vectors(doc_id, chunk_count)
    rbac.audit(event="document_remove", user_id=user.user_id, role=user.role, doc_id=doc_id, source="website")
    return {"doc_id": doc_id, "status": "removed"}


# ---------------------------------------------------------------- deal documents (db/prod_migration.sql section 5)
# Documents that belong to one deal, uploaded through the Copilot into DEAL_DOCS_BUCKET. A padlock per document:
#   locked (default) .. only people who can see the deal (rbac.can_see_deal)
#   unlocked .......... a general document of the deal's region; people outside the deal see the file, never the deal
# Every rule is in the database (rbac.can_see_doc, doc_create_for_deal, can_lock_doc, doc_set_lock, doc_delete);
# this code only calls them under the user's own signed identity.

deal_router = APIRouter()


class LockRequest(BaseModel):
    locked: bool


def _deal_or_404(user, deal_id):
    """The deal must exist and be visible to this user (deals row-level security); else 404."""
    if not _DEAL_ID_RE.match(deal_id or ""):
        raise HTTPException(status_code=404, detail="Deal not found.")
    with _tx(user.user_id) as cur:
        cur.execute('select 1 from deals where "Deal_ID" = %s', (deal_id,))
        if cur.fetchone() is None:
            raise HTTPException(status_code=404, detail="Deal not found.")


@deal_router.get("/deals/by-name")
def deal_by_name(name: str, user: rbac.CurrentUser = Depends(rbac.get_current_user)):
    """The one deal with this name that this user can see: {deal_id, deal_name}. 404 if none, 409 if several."""
    wanted = " ".join((name or "").split())[:200]
    if not wanted:
        raise HTTPException(status_code=404, detail="Deal not found.")
    with _tx(user.user_id) as cur:          # deals row-level security: only deals this user may see
        cur.execute('select "Deal_ID", "Deal_Name" from deals where lower(btrim("Deal_Name")) = lower(%s) limit 2',
                    (wanted,))
        rows = cur.fetchall()
    if not rows:
        raise HTTPException(status_code=404, detail="Deal not found.")
    if len(rows) > 1:
        raise HTTPException(status_code=409, detail="Several deals have this name.")
    return {"deal_id": rows[0][0], "deal_name": rows[0][1]}


@deal_router.post("/deals/{deal_id}/documents", status_code=201)
def upload_to_deal(deal_id: str, file: UploadFile = File(...), locked: bool = Form(True),
                   user: rbac.CurrentUser = Depends(rbac.get_current_user)):
    """Anyone who can see the deal may add a PDF to it. New documents are locked unless locked=false."""
    _deal_or_404(user, deal_id)
    filename, data = _read_pdf(file)
    doc_id = str(uuid.uuid4())
    s3_key = f"{DEAL_DOCS_PREFIX}{deal_id}/{doc_id}.pdf"
    try:
        with _tx(user.user_id, write=True) as cur:
            cur.execute("select rbac.doc_create_for_deal(%s, %s, %s, %s, %s, %s)",
                        (doc_id, filename, deal_id, len(data), s3_key, locked))
            region = cur.fetchone()[0]
    except psycopg2.errors.NoDataFound:
        raise HTTPException(status_code=404, detail="Deal not found.")
    if not _store(user, doc_id, s3_key, data,
                  {"doc_id": doc_id, "owner_id": user.user_id, "deal_id": deal_id, "region": region or ""},
                  bucket=DEAL_DOCS_BUCKET):
        return _get_item(user, doc_id)
    _worker.submit(_process, user.user_id, doc_id, filename, region, data, deal_id)
    rbac.audit(event="document_upload", user_id=user.user_id, role=user.role, doc_id=doc_id, deal_id=deal_id,
               region=region, filename=filename, size=len(data), locked=locked)
    return _get_item(user, doc_id)


@deal_router.get("/deals/{deal_id}/documents")
def list_deal_documents(deal_id: str, user: rbac.CurrentUser = Depends(rbac.get_current_user)):
    _deal_or_404(user, deal_id)
    with _tx(user.user_id) as cur:
        cur.execute(_ITEM_SQL + ' where d."Deal_ID" = %s order by d."Uploaded_At" desc', (deal_id,))
        rows = cur.fetchall()
    return [_item(r, user) for r in rows]


@deal_router.delete("/deals/{deal_id}/documents/{doc_id}", status_code=204)
def delete_deal_document(deal_id: str, doc_id: str, user: rbac.CurrentUser = Depends(rbac.get_current_user)):
    """Same rule as every document: the uploader or a system admin. Removes the row, the vectors and the file."""
    with _tx(user.user_id) as cur:
        cur.execute('select 1 from copilot_documents where "Doc_ID" = %s and "Deal_ID" = %s', (doc_id, deal_id))
        if cur.fetchone() is None:
            raise HTTPException(status_code=404, detail="Document not found.")
    try:
        with _tx(user.user_id, write=True) as cur:
            cur.execute("select * from rbac.doc_delete(%s)", (doc_id,))
            s3_key, chunk_count, _status = cur.fetchone()
    except psycopg2.errors.NoDataFound:
        raise HTTPException(status_code=404, detail="Document not found.")
    except psycopg2.errors.InsufficientPrivilege:
        raise HTTPException(status_code=403, detail="Only the uploader or a system admin can delete this document.")
    _delete_vectors(doc_id, chunk_count)      # a document still processing is cleaned up by its worker
    if s3_key:
        try:
            _s3().delete_object(Bucket=DEAL_DOCS_BUCKET, Key=s3_key)
        except Exception:  # noqa: BLE001
            log.exception(f"could not delete s3://{DEAL_DOCS_BUCKET}/{s3_key}")
    rbac.audit(event="document_delete", user_id=user.user_id, role=user.role, doc_id=doc_id, deal_id=deal_id)
    return Response(status_code=204)


@deal_router.get("/documents/{doc_id}/view")
def view_document(doc_id: str, user: rbac.CurrentUser = Depends(rbac.get_current_user)):
    """A link to the PDF that works for VIEW_LINK_SECONDS. Only deal documents (the Copilot stores those; the
    website's own uploads stay in the website's bucket) and only one this user may see."""
    with _tx(user.user_id) as cur:
        cur.execute('select "S3_Key", "Filename" from copilot_documents where "Doc_ID" = %s and "Deal_ID" is not null',
                    (doc_id,))
        row = cur.fetchone()
    if not row or not row[0]:
        raise HTTPException(status_code=404, detail="Document not found.")
    s3_key, filename = row
    safe_name = re.sub(r'[^A-Za-z0-9._ -]', "_", filename or "document.pdf")
    try:
        url = _s3().generate_presigned_url(
            "get_object", ExpiresIn=VIEW_LINK_SECONDS,
            Params={"Bucket": DEAL_DOCS_BUCKET, "Key": s3_key, "ResponseContentType": "application/pdf",
                    "ResponseContentDisposition": f'inline; filename="{safe_name}"'})
    except Exception:  # noqa: BLE001
        log.exception(f"could not make a view link for {doc_id}")
        raise HTTPException(status_code=503, detail="The document cannot be opened right now.")
    rbac.audit(event="document_view", user_id=user.user_id, role=user.role, doc_id=doc_id)
    return {"url": url, "expires_in": VIEW_LINK_SECONDS}


@deal_router.patch("/documents/{doc_id}/lock")
def set_lock(doc_id: str, body: LockRequest, user: rbac.CurrentUser = Depends(rbac.get_current_user)):
    try:
        with _tx(user.user_id, write=True) as cur:
            cur.execute("select rbac.doc_set_lock(%s, %s)", (doc_id, body.locked))
    except psycopg2.errors.NoDataFound:
        raise HTTPException(status_code=404, detail="Document not found.")
    except psycopg2.errors.InvalidParameterValue:
        raise HTTPException(status_code=400, detail="Only deal documents can be locked or unlocked.")
    except psycopg2.errors.InsufficientPrivilege:
        raise HTTPException(status_code=403, detail="Only the uploader, the deal owner, a region admin or an admin "
                                                    "can lock or unlock this document.")
    rbac.audit(event="document_lock", user_id=user.user_id, role=user.role, doc_id=doc_id, locked=body.locked)
    return _get_item(user, doc_id)


# ---------------------------------------------------------------- documents of deleted deals
# When a deal is deleted in the CRM, the database hides its documents from everyone at once (rbac.can_see_doc).
# This removes them for good: search data, the PDF, then the row. At start-up and every DEAL_CLEANUP_MINUTES.

DEAL_CLEANUP_MINUTES = float(os.getenv("DEAL_CLEANUP_MINUTES") or 20)      # 0 = off
_cleanup = {"thread": None, "stop": threading.Event()}


def cleanup_deleted_deals(limit=200):
    """Removes up to `limit` documents whose deal no longer exists. Returns how many. Never raises."""
    try:
        with _tx(rbac.LOOKUP_USER) as cur:
            cur.execute("select doc_id, s3_key, chunk_count from rbac.deal_docs_orphaned(%s)", (limit,))
            rows = cur.fetchall()
    except Exception:  # noqa: BLE001
        log.exception("could not look for documents of deleted deals")
        return 0
    removed = 0
    for doc_id, s3_key, chunk_count in rows:
        _delete_vectors(doc_id, chunk_count)       # a document still processing is cleaned up by its worker
        if s3_key:
            try:
                _s3().delete_object(Bucket=DEAL_DOCS_BUCKET, Key=s3_key)
            except Exception:  # noqa: BLE001
                log.exception(f"could not delete s3://{DEAL_DOCS_BUCKET}/{s3_key}; tried again next time")
                continue                           # keep the row (still hidden) so the file is not forgotten
        try:
            with _tx(rbac.LOOKUP_USER, write=True) as cur:
                cur.execute("select rbac.doc_purge_orphan(%s)", (doc_id,))
                if cur.fetchone()[0]:
                    removed += 1
                    rbac.audit(event="document_delete", user_id="system", role="system", doc_id=doc_id,
                               reason="deal deleted")
        except Exception:  # noqa: BLE001
            log.exception(f"could not remove the row of {doc_id}")
    if removed:
        log.info(f"removed {removed} document(s) of deleted deals")
    return removed


def _cleanup_loop():
    while True:
        cleanup_deleted_deals()
        if _cleanup["stop"].wait(DEAL_CLEANUP_MINUTES * 60):
            return


def start_cleanup():
    """Starts the background clean-up of documents of deleted deals (no-op when off or already running)."""
    if DEAL_CLEANUP_MINUTES <= 0 or _cleanup["thread"] is not None:
        return False
    _cleanup["thread"] = threading.Thread(target=_cleanup_loop, name="deal-doc-cleanup", daemon=True)
    _cleanup["thread"].start()
    return True
