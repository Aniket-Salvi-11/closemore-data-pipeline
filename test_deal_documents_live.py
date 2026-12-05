"""
Part 2 of test_deal_documents.py (run it with:  python test_deal_documents.py --live).

The deal-document API end to end with real S3, S3 Vectors and the embedding model, on the demo database:
upload to a deal, list, the 5-minute view link, the padlock, deal-first search, delete. Every test file is
deleted again at the end.
"""
import time

import requests

import copilot_docs as docs
import copilot_rbac as rbac
from run_phase3 import tiny_pdf
from test_deal_documents import (ASHA, KENJI, NEHA, PRIYA, RAHUL, TEST_PREFIX, ZARA)

PHRASE = "Zara renewal terms: a 17 percent discount if signed before March"


def run(record, wait_seconds=300):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(rbac.router)
    app.include_router(docs.router)
    client = TestClient(app)
    H = lambda uid: {rbac.DEMO_HEADER: uid}
    pdf_a = tiny_pdf("Zara contract", [PHRASE, "Payment within 30 days."])
    pdf_b = tiny_pdf("Zara price list", ["Zara price list for Indore: standard plan 1200 per month."])
    created = []

    def upload(uid, name, data, locked=None, deal=ZARA):
        form = {} if locked is None else {"locked": "true" if locked else "false"}
        return client.post(f"/deals/{deal}/documents", headers=H(uid), data=form,
                           files={"file": (name, data, "application/pdf")})

    try:
        print("\nAPI: UPLOAD TO A DEAL")
        r = upload(PRIYA, f"{TEST_PREFIX}contract.pdf", pdf_a)
        ok = r.status_code == 201
        record("Priya uploads a contract to ZARA -> 201, locked", ok and r.json().get("locked") is True,
               r.text[:200])
        a = r.json()["doc_id"] if ok else None
        if a:
            created.append(a)
        r = upload(PRIYA, f"{TEST_PREFIX}price.pdf", pdf_b, locked=False)
        ok = r.status_code == 201
        record("Priya uploads a price list, unlocked -> 201", ok and r.json().get("locked") is False, r.text[:200])
        b = r.json()["doc_id"] if ok else None
        if b:
            created.append(b)
        record("Neha (not on the deal) cannot upload to it -> 404",
               upload(NEHA, f"{TEST_PREFIX}x.pdf", pdf_b).status_code == 404)
        record("a text file -> 415", upload(PRIYA, f"{TEST_PREFIX}x.txt", b"hello").status_code == 415)
        if not (a and b):
            return

        print(f"\nPROCESSING (waiting up to {wait_seconds}s)")
        deadline, states = time.time() + wait_seconds, {}
        while time.time() < deadline:
            states = {d: client.get(f"/documents/{d}", headers=H(ASHA)).json().get("status") for d in (a, b)}
            if all(s in ("ready", "failed") for s in states.values()):
                break
            time.sleep(2)
        record("both documents become ready", all(s == "ready" for s in states.values()), str(states))

        print("\nAPI: LIST")
        lst = client.get(f"/deals/{ZARA}/documents", headers=H(RAHUL))
        items = {d["doc_id"]: d for d in lst.json()} if lst.status_code == 200 else {}
        record("Rahul (team) lists both ZARA documents, with the deal name", set(items) >= {a, b}
               and items[a]["deal_name"] == "ZARA - Deal", lst.text[:200])
        record("Rahul (team, not uploader or owner) has no padlock button", items.get(a, {}).get("can_lock") is False)
        mine = {d["doc_id"]: d for d in client.get(f"/deals/{ZARA}/documents", headers=H(PRIYA)).json()}
        record("Priya (owner) has the padlock button", mine.get(a, {}).get("can_lock") is True)
        record("Kenji cannot list ZARA's documents -> 404",
               client.get(f"/deals/{ZARA}/documents", headers=H(KENJI)).status_code == 404)
        neha = {d["doc_id"]: d for d in client.get("/documents", headers=H(NEHA)).json()}
        record("Neha's Documents list: the unlocked price list, not the contract", b in neha and a not in neha)
        record("... shown as a plain document: no deal id, no deal name, no padlock",
               neha.get(b, {}).get("deal_id") is None and neha.get(b, {}).get("deal_name") is None
               and neha.get(b, {}).get("locked") is None, str(neha.get(b)))

        r = client.get("/deals/by-name", params={"name": "  zara - deal "}, headers=H(RAHUL))
        record("Rahul finds ZARA by its name (any case, extra spaces)", r.status_code == 200
               and r.json().get("deal_id") == ZARA, r.text[:200])
        record("Neha cannot find ZARA by name -> 404",
               client.get("/deals/by-name", params={"name": "ZARA - Deal"}, headers=H(NEHA)).status_code == 404)

        print("\nAPI: VIEW (5-minute link)")
        v = client.get(f"/documents/{a}/view", headers=H(PRIYA))
        url = v.json().get("url") if v.status_code == 200 else None
        record("Priya gets a view link", bool(url) and v.json().get("expires_in") == 300, v.text[:200])
        if url:
            got = requests.get(url, timeout=30)
            record("the link opens the PDF", got.status_code == 200 and got.content.startswith(b"%PDF"),
                   f"HTTP {got.status_code}")
        record("Neha gets no link for the locked contract -> 404",
               client.get(f"/documents/{a}/view", headers=H(NEHA)).status_code == 404)
        record("Neha gets a link for the unlocked price list",
               client.get(f"/documents/{b}/view", headers=H(NEHA)).status_code == 200)

        print("\nAPI: PADLOCK")
        lock = lambda uid, d, v: client.patch(f"/documents/{d}/lock", headers=H(uid), json={"locked": v})
        record("Neha cannot lock the price list -> 403", lock(NEHA, b, True).status_code == 403)
        r = lock(PRIYA, b, True)
        record("Priya locks it -> 200, locked", r.status_code == 200 and r.json().get("locked") is True, r.text[:200])
        record("... Neha can no longer open it -> 404",
               client.get(f"/documents/{b}", headers=H(NEHA)).status_code == 404)
        lock(PRIYA, b, False)

        print("\nSEARCH (deal documents first)")
        qv = [float(x) for x in docs._embed().encode(["What discount do Zara's renewal terms give?"],
                                                     normalize_embeddings=True)[0]]

        def ids(uid, focus):
            docs.set_focus(lambda: focus)
            return [(h.get("metadata") or {}).get("doc_id") for h in docs.search(rbac.load_user(uid), qv, 5)]

        got = ids(RAHUL, [ZARA])
        record("Rahul, question names ZARA: ZARA's documents come first", got[:1] and got[0] in (a, b), str(got[:3]))
        got = ids(NEHA, [ZARA])
        record("Neha never gets the locked contract (even when ZARA is named)", a not in got, str(got[:3]))
        record("Neha does get the unlocked price list", b in got, str(got[:5]))
        got = ids(KENJI, [ZARA])
        record("Kenji (Japan) gets neither", not ({a, b} & set(got)), str(got[:3]))
        docs.set_focus(lambda: [])

        print("\nA DEAL IS DELETED (clean-up with real S3)")
        from test_deal_documents import _admin
        temp_deal = TEST_PREFIX + "deal-live"
        with _admin() as cur:
            cur.execute("set session_replication_role = replica")
            cur.execute('create temp table _d as select * from deals where "Deal_ID" = %s', (ZARA,))
            cur.execute('update _d set "Deal_ID" = %s, "Deal_Name" = %s', (temp_deal, temp_deal))
            cur.execute("insert into deals select * from _d")
        r = upload(PRIYA, f"{TEST_PREFIX}gone.pdf", pdf_b, deal=temp_deal)
        g = r.json().get("doc_id") if r.status_code == 201 else None
        if g:
            created.append(g)
            deadline = time.time() + wait_seconds
            while time.time() < deadline and client.get(f"/documents/{g}", headers=H(ASHA)).json().get("status") == "processing":
                time.sleep(2)
            gkey = f"{docs.DOCS_PREFIX}deals/{temp_deal}/{g}.pdf"
            with _admin() as cur:
                cur.execute('delete from deals where "Deal_ID" = %s', (temp_deal,))
            record("after the deal is deleted, Priya cannot open the document -> 404",
                   client.get(f"/documents/{g}/view", headers=H(PRIYA)).status_code == 404)
            record("the clean-up removes it", docs.cleanup_deleted_deals() >= 1)
            try:
                docs._s3().head_object(Bucket=docs.DOCS_BUCKET, Key=gkey)
                record("... the PDF is gone from S3", False, gkey)
            except Exception:  # noqa: BLE001
                record("... the PDF is gone from S3", True)
            left = docs._s3v().get_vectors(vectorBucketName=docs.VECTOR_BUCKET, indexName=docs.DOCS_INDEX,
                                           keys=[f"{g}#0"], returnMetadata=False, returnData=False)
            record("... and its search vectors", not left.get("vectors"))
            created.remove(g)
        else:
            record("upload to the deal that will be deleted", False, r.text[:200])

        print("\nAPI: DELETE")
        record("Rahul cannot delete Priya's contract -> 403",
               client.delete(f"/documents/{a}", headers=H(RAHUL)).status_code == 403)
        record("Priya deletes both -> 204", all(client.delete(f"/documents/{d}", headers=H(PRIYA)).status_code == 204
                                                for d in (a, b)))
        left = docs._s3v().get_vectors(vectorBucketName=docs.VECTOR_BUCKET, indexName=docs.DOCS_INDEX,
                                       keys=[f"{a}#0", f"{b}#0"], returnMetadata=False, returnData=False)
        record("their search vectors are removed", not left.get("vectors"))
        created.clear()
    finally:
        for d in created:
            client.delete(f"/documents/{d}", headers=H(ASHA))
