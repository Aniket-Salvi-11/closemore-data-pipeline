"""
test_deal_documents_api.py -- the deal-document API (copilot_docs.deal_router) on a TEST database.

The real code and the real database rules (db/prod_migration.sql section 5) run; only S3, S3 Vectors, the
embedding model and the PDF reader are replaced by small fakes, so no AWS account is needed. Users come in the
production way: the website backend's service key + X-Copilot-User-Id (website_connector.py, service mode).

Run on a TEST server only, AFTER db/test_prod_migration.py (it leaves the migration applied and the made-up
users / deals in place):
    python test_deal_documents_api.py          (edit the settings below if your test server differs)
Never run it against the shared database.
"""
import os
import sys
import tempfile

import psycopg2

TEST_DB = dict(host="localhost", port=5433, dbname="closemore_next_test")
SERVICE_KEY = "test-service-key-" + "x" * 32

with psycopg2.connect(user="postgres", **TEST_DB) as _c, _c.cursor() as _cur:
    _cur.execute("select current_database(), (select secret from rbac.app_secret limit 1)")
    _db, _secret = _cur.fetchone()
if _db != "closemore_next_test":
    sys.exit(f"Refusing: {_db} is not the test database.")
os.environ.update({
    "COPILOT_DB_HOST": TEST_DB["host"], "COPILOT_DB_PORT": str(TEST_DB["port"]), "COPILOT_DB_NAME": _db,
    "COPILOT_DB_USER": "copilot_app", "COPILOT_DB_PASSWORD": os.getenv("TEST_COPILOT_PASSWORD", "copilotpw"),
    "COPILOT_RBAC_SECRET": _secret, "PGSSLMODE": "disable", "RBAC_MODE": "production",
    "WEBSITE_AUTH_MODE": "service", "COPILOT_SERVICE_KEY": SERVICE_KEY, "RBAC_LOOKUP_USER": "u-sys",
    "RBAC_AUDIT_DIR": tempfile.mkdtemp(prefix="deal-docs-audit-"),     # never into the real logs
    "DEAL_DOCS_BUCKET": "", "DEAL_DOCS_PREFIX": "",          # empty = the production defaults
    "LEGACY_DOCS_INDEX": "",                                  # as in production (CLAUDE_CODE_SETUP_TASK.md)
})

from fastapi import FastAPI                 # noqa: E402
from fastapi.testclient import TestClient   # noqa: E402

import copilot_docs as docs                 # noqa: E402
import copilot_rbac as rbac                 # noqa: E402

ok = fail = 0


def check(name, cond, detail=""):
    global ok, fail
    if cond:
        ok += 1; print("ok  ", name)
    else:
        fail += 1; print("FAIL", name, detail)


# ------------------------------------------------------------------ fakes for AWS, the model and the PDF reader
class FakeS3:
    def __init__(self):
        self.objects = {}

    def put_object(self, Bucket, Key, Body, **_):
        self.objects[(Bucket, Key)] = Body

    def delete_object(self, Bucket, Key):
        self.objects.pop((Bucket, Key), None)

    def generate_presigned_url(self, op, Params, ExpiresIn):
        return f"https://{Params['Bucket']}.s3.example/{Params['Key']}?expires={ExpiresIn}"


def _match(meta, flt):
    if not flt:
        return True
    if "$and" in flt:
        return all(_match(meta, f) for f in flt["$and"])
    (field, cond), = flt.items()
    return meta.get(field) in cond["$in"]


class FakeVectors:
    def __init__(self):
        self.vectors = {}

    def put_vectors(self, vectors, **_):
        for v in vectors:
            self.vectors[v["key"]] = v

    def delete_vectors(self, keys, **_):
        for k in keys:
            self.vectors.pop(k, None)

    def query_vectors(self, topK, filter=None, **_):
        hits = [{"key": k, "metadata": v["metadata"], "distance": 0.1}
                for k, v in self.vectors.items() if _match(v["metadata"], filter)]
        return {"vectors": hits[:topK]}


class FakeModel:
    def encode(self, texts, **_):
        return [[0.1] * 384 for _ in texts]


class NowWorker:
    def submit(self, fn, *args):
        fn(*args)


s3, vectors = FakeS3(), FakeVectors()
docs._state.update({"s3": s3, "s3vectors": vectors, "embed": FakeModel()})
docs._worker = NowWorker()
docs.pdf_chunker.chunk_pdf = lambda path: [{"page": 1, "text": "Renewal terms: 17 percent discount.", "group": None}]

app = FastAPI()
app.include_router(docs.deal_router)
app.include_router(docs.deal_router, prefix="/v1")
client = TestClient(app)
PDF = b"%PDF-1.4 test"


def H(uid):
    return {"X-Copilot-Service-Key": SERVICE_KEY, "X-Copilot-User-Id": uid}


def upload(uid, deal, locked=None, name="contract.pdf", data=PDF):
    form = {} if locked is None else {"locked": "true" if locked else "false"}
    return client.post(f"/deals/{deal}/documents", headers=H(uid), data=form,
                       files={"file": (name, data, "application/pdf")})


# ------------------------------------------------------------------ tests
created = []
try:
    print("\nWHO IS ASKING")
    r = client.get("/deals/d1/documents", headers={"X-Copilot-User-Id": "u-rep-east"})
    check("no service key -> 401", r.status_code == 401, r.text)

    print("\nUPLOAD")
    r = upload("u-rep-east", "d1")
    check("deal owner uploads -> 201, locked, ready", r.status_code == 201 and r.json()["locked"] is True
          and r.json()["status"] == "ready" and r.json()["deal_name"] == "East deal", r.text)
    a = r.json().get("doc_id"); created.append(a)
    key = ("dev-closemore", f"copilot-docs/prod/deals/d1/{a}.pdf")
    check("stored in the deal folder of the default bucket", key in s3.objects, list(s3.objects))
    check("vectors carry the deal id", vectors.vectors.get(f"{a}#0", {}).get("metadata", {}).get("deal_id") == "d1")
    r = upload("u-sa-east", "d6", locked=False, name="price.pdf")
    check("sales admin uploads an unlocked document to an East deal", r.status_code == 201
          and r.json()["locked"] is False, r.text)
    b = r.json().get("doc_id"); created.append(b)
    check("someone who cannot see the deal -> 404", upload("u-rep-west", "d1").status_code == 404)
    check("other company -> 404", upload("u-b-sys", "d1").status_code == 404)
    check("not a PDF -> 415", upload("u-rep-east", "d1", name="x.txt", data=b"hello").status_code == 415)
    check("odd deal id -> 404", upload("u-rep-east", "d1;drop").status_code == 404)
    check("the /v1 path works too", client.get("/v1/deals/d1/documents", headers=H("u-rep-east")).status_code == 200)

    print("\nLIST AND FIND")
    lst = client.get("/deals/d1/documents", headers=H("u-sa-east"))
    check("region admin lists the deal's documents", lst.status_code == 200
          and [d["doc_id"] for d in lst.json()] == [a], lst.text)
    check("... and may switch the padlock", lst.json()[0]["can_lock"] is True)
    check("someone who cannot see the deal cannot list it -> 404",
          client.get("/deals/d1/documents", headers=H("u-rep-west")).status_code == 404)
    r = client.get("/deals/by-name", params={"name": "  east DEAL "}, headers=H("u-rep-east"))
    check("finds a deal by its name", r.status_code == 200 and r.json()["deal_id"] == "d1", r.text)
    check("a deal the user cannot see is not found by name",
          client.get("/deals/by-name", params={"name": "East deal"}, headers=H("u-rep-west")).status_code == 404)

    print("\nVIEW LINK")
    r = client.get(f"/documents/{a}/view", headers=H("u-rep-east"))
    check("5-minute link to the PDF in the deal bucket", r.status_code == 200 and r.json()["expires_in"] == 300
          and "dev-closemore" in r.json()["url"] and f"deals/d1/{a}.pdf" in r.json()["url"], r.text)
    check("no link for someone who cannot see the document -> 404",
          client.get(f"/documents/{a}/view", headers=H("u-rep-west")).status_code == 404)
    check("the unlocked document opens for a same-region rep not on the deal",
          client.get(f"/documents/{b}/view", headers=H("u-rep-east")).status_code == 200)

    print("\nPADLOCK")
    lock = lambda uid, d, v: client.patch(f"/documents/{d}/lock", headers=H(uid), json={"locked": v})
    check("a rep who only sees the file cannot lock it -> 403", lock("u-rep-east", b, True).status_code == 403)
    r = lock("u-sa-east", b, True)
    check("the uploader locks it -> 200", r.status_code == 200 and r.json()["locked"] is True, r.text)
    check("... the rep can no longer open it -> 404",
          client.get(f"/documents/{b}/view", headers=H("u-rep-east")).status_code == 404)
    check("lock needs true/false -> 422", lock("u-sa-east", b, "maybe").status_code == 422)
    lock("u-sa-east", b, False)

    print("\nSEARCH (documents of a named deal first; the database re-checks every hit)")
    sys_user, rep_east, rep_west = (rbac.load_user(u) for u in ("u-sys", "u-rep-east", "u-rep-west"))

    def found(user, focus):
        docs.set_focus(lambda: focus)
        return {(h.get("metadata") or {}).get("doc_id") for h in docs.search(user, [0.1] * 384, 5)}

    check("a system admin finds both", {a, b} <= found(sys_user, ["d1"]))
    got = found(rep_east, ["d6"])
    check("a same-region rep not on the deal finds its unlocked document", b in got, got)
    lock("u-sa-east", b, True)
    check("... but not once it is locked", b not in found(rep_east, ["d6"]))
    lock("u-sa-east", b, False)
    check("a rep of another region finds neither", not ({a, b} & found(rep_west, ["d1"])))
    docs.set_focus(lambda: [])

    print("\nREGION SPELLING (S3 Vectors compares exactly)")
    check("' east ', 'EAST' -> 'East'; 'latam' -> 'LATAM'; 'north-east' -> 'North-East'",
          [docs._canon_region(x) for x in (" east ", "EAST", "latam", "north-east", "")]
          == ["East", "East", "LATAM", "North-East", None])
    check("a rep with 'EAST' in the profile searches 'EAST' and 'East'", docs._region_filter(rep_east) == ["EAST", "East"])
    check("vectors are stored with the database's spelling", vectors.vectors[f"{b}#0"]["metadata"]["region"] == "East")

    print("\nA DEAL IS DELETED IN THE CRM")
    with psycopg2.connect(user="postgres", **TEST_DB) as c, c.cursor() as cur:   # a deal, its document, then delete
        cur.execute('''insert into deals ("Deal_ID","Deal_Name","Associated_Contact_ID","Pipeline_ID","Current_Stage",
                       "Deal_Value","Expected_Close_Date","Probability_Percentage","Owner_ID","Status","Region",
                       "Organization_ID") select 'd-gone', 'Gone deal', "Associated_Contact_ID", "Pipeline_ID",
                       'New', 1, current_date, 50, 'u-rep-east', 'Open', 'East', "Organization_ID"
                       from deals where "Deal_ID" = 'd1' ''')
    r = upload("u-rep-east", "d-gone", locked=False, name="gone.pdf")
    g = r.json().get("doc_id"); created.append(g)
    gone_key = ("dev-closemore", f"copilot-docs/prod/deals/d-gone/{g}.pdf")
    check("a document on the deal that will be deleted", r.status_code == 201 and gone_key in s3.objects, r.text)
    with psycopg2.connect(user="postgres", **TEST_DB) as c, c.cursor() as cur:
        cur.execute("""delete from deals where "Deal_ID" = 'd-gone'""")
    check("right after the deal is deleted, nobody sees the document (not even unlocked, not even an admin)",
          all(client.get(f"/documents/{g}/view", headers=H(u)).status_code == 404
              for u in ("u-rep-east", "u-sa-east", "u-sys")))
    check("... and search no longer returns it", g not in found(sys_user, []))
    check("the clean-up removes it", docs.cleanup_deleted_deals() == 1)
    check("... the PDF, the search data and the row are gone", gone_key not in s3.objects
          and f"{g}#0" not in vectors.vectors and not any(k.startswith(g) for k in vectors.vectors))
    with psycopg2.connect(user="postgres", **TEST_DB) as c, c.cursor() as cur:
        cur.execute('select count(*) from copilot_documents where "Doc_ID" = %s', (g,))
        check("... including the row", cur.fetchone()[0] == 0)
    check("documents of deals that still exist are kept", key in s3.objects and f"{b}#0" in vectors.vectors)
    check("running it again finds nothing", docs.cleanup_deleted_deals() == 0)
    created.remove(g)

    print("\nDELETE")
    check("a sales admin who is not the uploader -> 403",
          client.delete(f"/deals/d1/documents/{a}", headers=H("u-sa-east")).status_code == 403)
    check("wrong deal in the path -> 404",
          client.delete(f"/deals/d6/documents/{a}", headers=H("u-rep-east")).status_code == 404)
    check("the uploader deletes -> 204",
          client.delete(f"/deals/d1/documents/{a}", headers=H("u-rep-east")).status_code == 204)
    check("... file and vectors are gone", key not in s3.objects and f"{a}#0" not in vectors.vectors)
    created.remove(a)
finally:
    with psycopg2.connect(user="postgres", **TEST_DB) as c, c.cursor() as cur:
        cur.execute('delete from copilot_documents where "Doc_ID" = any(%s)', (created,))

print(f"\n{ok}/{ok + fail} passed")
sys.exit(1 if fail else 0)
