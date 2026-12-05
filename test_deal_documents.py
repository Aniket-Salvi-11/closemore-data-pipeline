"""
test_deal_documents.py -- who may see, upload, lock and delete DEAL documents (06_deal_documents.sql).

Runs against the PRIVATE demo database (closemore_demo) as the real app role (copilot_app, signed identity),
exactly like the server does. Part 1 needs no AWS: test rows are written straight into copilot_documents
through the rbac.* functions and removed again at the end.

    python test_deal_documents.py            # rules only (fast)
    python test_deal_documents.py --live     # + the API with real S3 / S3 Vectors / embeddings (Part 2)

People (demo data):
    Priya  seed-u-5   Sales_Rep  Indore      owner of "ZARA - Deal" (Indore)
    Rahul  seed-u-12  Sales_Rep  Indore      on the ZARA deal team
    Neha   seed-u-30  Sales_Rep  Indore      same region, NOT on the ZARA deal
    Kenji  seed-u-15  Sales_Rep  Japan       other region
    Imran  seed-u-6   Sales_Rep  East        owner of an East deal
    Meera  seed-u-2   Sales_Admin East       region admin of East
    Dev    u-...-566  Sales_Admin (no region) sees everything
    Asha   seed-u-1   System_Admin
"""
import argparse
import sys
import uuid
from contextlib import contextmanager

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

import psycopg2

import copilot_docs as docs

PRIYA, RAHUL, NEHA, KENJI, IMRAN = "seed-u-5", "seed-u-12", "seed-u-30", "seed-u-15", "seed-u-6"
MEERA, DEV, ASHA = "seed-u-2", "u-1786635589299-566", "seed-u-1"
NAMES = {PRIYA: "Priya", RAHUL: "Rahul", NEHA: "Neha", KENJI: "Kenji", IMRAN: "Imran",
         MEERA: "Meera", DEV: "Dev", ASHA: "Asha"}
ZARA = "d-1790309127365-980"          # Indore, owner Priya, team Rahul
TEST_PREFIX = "dealdoc-test-"

RESULTS = []


def record(name, ok, detail=""):
    RESULTS.append(ok)
    print(f"  {'ok  ' if ok else 'FAIL'} {name}" + (f"  ({detail})" if detail and not ok else ""))


def as_user(uid, sql, args=(), write=False):
    """Runs one statement as that person (copilot_app + signed identity). Returns rows, or the error class."""
    try:
        with docs._tx(uid, write=write) as cur:
            cur.execute(sql, args)
            return cur.fetchall() if cur.description else []
    except psycopg2.Error as e:
        return type(e).__name__


def sees(uid, doc_id):
    rows = as_user(uid, 'select 1 from copilot_documents where "Doc_ID" = %s', (doc_id,))
    return isinstance(rows, list) and len(rows) == 1


def create(uid, deal_id, locked=True):
    doc_id = TEST_PREFIX + uuid.uuid4().hex[:12]
    res = as_user(uid, "select rbac.doc_create_for_deal(%s, %s, %s, %s, %s, %s)",
                  (doc_id, f"{doc_id}.pdf", deal_id, 10, None, locked), write=True)
    return doc_id if isinstance(res, list) else res


def east_deal_of_imran():
    rows = as_user(ASHA, '''select "Deal_ID" from deals where "Owner_ID" = %s and "Region" = 'East'
                             order by "Deal_ID" limit 1''', (IMRAN,))
    return rows[0][0] if isinstance(rows, list) and rows else None


@contextmanager
def _admin():
    """The demo database's owner, for creating / deleting a test deal (the CRM side; the app never does this)."""
    from run_phase3 import admin_connect
    conn = admin_connect(None)
    try:
        with conn.cursor() as cur:
            cur.execute("select current_database()")
            if cur.fetchone()[0] != "closemore_demo":
                raise SystemExit("Refusing: not the demo database.")
            yield cur
        conn.commit()
    finally:
        conn.close()


def cleanup():
    with _admin() as cur:      # test deals (normally already deleted by the test)
        cur.execute('delete from deals where "Deal_ID" like %s', (TEST_PREFIX + "%",))
    # Asha (system admin) may delete every test row; rows only, no files were stored in Part 1.
    rows = as_user(ASHA, 'select "Doc_ID" from copilot_documents where "Doc_ID" like %s', (TEST_PREFIX + "%",))
    for (doc_id,) in rows if isinstance(rows, list) else []:
        as_user(ASHA, "select * from rbac.doc_delete(%s)", (doc_id,), write=True)


def part1_rules():
    print("\nSETUP")
    pol = as_user(ASHA, "select pg_get_expr(polqual, polrelid) from pg_policy where polname = 'copilot_documents_select'")
    record("06_deal_documents.sql rule is active (not replaced by 05 run again)",
           isinstance(pol, list) and bool(pol) and "can_see_doc(" in pol[0][0], str(pol))
    east = east_deal_of_imran()
    print("\nUPLOAD TO A DEAL (rbac.doc_create_for_deal)")
    locked = create(PRIYA, ZARA)
    record("Priya (owner) uploads to ZARA", locked.startswith(TEST_PREFIX), locked)
    team = create(RAHUL, ZARA, locked=False)
    record("Rahul (deal team) uploads to ZARA, unlocked", team.startswith(TEST_PREFIX), team)
    record("Neha (same region, not on the deal) cannot upload to ZARA", create(NEHA, ZARA) == "NoDataFound")
    record("Kenji (other region) cannot upload to ZARA", create(KENJI, ZARA) == "NoDataFound")
    record("unknown deal -> not found", create(ASHA, "no-such-deal") == "NoDataFound")
    east_doc = create(IMRAN, east) if east else "no East deal"
    record("Imran uploads to his East deal", str(east_doc).startswith(TEST_PREFIX), east_doc)
    region = as_user(ASHA, 'select "Region", "Locked" from copilot_documents where "Doc_ID" = %s', (locked,))
    record("region comes from the deal, new uploads are locked", region == [("Indore", True)], str(region))

    print("\nWHO SEES A LOCKED DEAL DOCUMENT (ZARA, Indore)")
    want = {PRIYA: True, RAHUL: True, NEHA: False, KENJI: False, IMRAN: False, MEERA: False, DEV: True, ASHA: True}
    for uid, w in want.items():
        record(f"{NAMES[uid]:6} {'sees' if w else 'does not see'} it", sees(uid, locked) == w)

    print("\nWHO SEES AN UNLOCKED DEAL DOCUMENT (= a general Indore document)")
    want = {PRIYA: True, RAHUL: True, NEHA: True, KENJI: False, IMRAN: False, MEERA: False, DEV: True, ASHA: True}
    for uid, w in want.items():
        record(f"{NAMES[uid]:6} {'sees' if w else 'does not see'} it", sees(uid, team) == w)
    deal_name = as_user(NEHA, '''select dl."Deal_Name" from copilot_documents d
                                 left join deals dl on dl."Deal_ID" = d."Deal_ID" where d."Doc_ID" = %s''', (team,))
    record("Neha sees the file but NOT the deal name", deal_name == [(None,)], str(deal_name))

    if str(east_doc).startswith(TEST_PREFIX):
        print("\nREGION ADMIN (East)")
        record("Meera (East admin) sees Imran's locked East document", sees(MEERA, east_doc))
        record("Priya (Indore) does not", not sees(PRIYA, east_doc))

    print("\nPADLOCK (rbac.doc_set_lock)")
    lock = lambda uid, d, v: as_user(uid, "select rbac.doc_set_lock(%s, %s)", (d, v), write=True)
    record("Neha cannot lock the unlocked one (not uploader/owner/admin)", lock(NEHA, team, True) == "InsufficientPrivilege")
    record("Kenji cannot (cannot even see it) -> not found", lock(KENJI, team, True) == "NoDataFound")
    record("Rahul (uploader) locks his document", isinstance(lock(RAHUL, team, True), list))
    record("... now Neha no longer sees it", not sees(NEHA, team))
    record("Priya (deal owner) unlocks Rahul's document", isinstance(lock(PRIYA, team, False), list))
    record("... and Neha sees it again", sees(NEHA, team))
    record("Asha (system admin) may switch it", isinstance(lock(ASHA, team, False), list))
    if str(east_doc).startswith(TEST_PREFIX):
        record("Meera (region admin) unlocks Imran's East document", isinstance(lock(MEERA, east_doc, False), list))
        record("... Imran (owner) still sees it", sees(IMRAN, east_doc))
    general = as_user(ASHA, 'select "Doc_ID" from copilot_documents where "Deal_ID" is null limit 1')
    if isinstance(general, list) and general:
        record("a general document has no padlock -> refused", lock(ASHA, general[0][0], True) == "InvalidParameterValue")

    print("\nDELETE (unchanged: uploader or system admin)")
    delete = lambda uid, d: as_user(uid, "select * from rbac.doc_delete(%s)", (d,), write=True)
    record("Rahul (team, not uploader) cannot delete Priya's document", delete(RAHUL, locked) == "InsufficientPrivilege")
    record("Neha cannot delete what she cannot see -> not found", delete(NEHA, locked) == "NoDataFound")
    record("Priya deletes her own document", isinstance(delete(PRIYA, locked), list))

    print("\nA DEAL IS DELETED")
    temp_deal = TEST_PREFIX + "deal-" + uuid.uuid4().hex[:8]
    with _admin() as cur:      # a copy of ZARA (same owner, team and region), deleted again below
        cur.execute("set session_replication_role = replica")
        cur.execute('create temp table _d as select * from deals where "Deal_ID" = %s', (ZARA,))
        cur.execute('update _d set "Deal_ID" = %s, "Deal_Name" = %s', (temp_deal, temp_deal))
        cur.execute("insert into deals select * from _d")
    kept = create(PRIYA, ZARA)
    gone_locked, gone_open = create(PRIYA, temp_deal), create(PRIYA, temp_deal, locked=False)
    record("documents on the deal that will be deleted", all(str(d).startswith(TEST_PREFIX)
                                                            for d in (kept, gone_locked, gone_open)))
    with _admin() as cur:
        cur.execute('delete from deals where "Deal_ID" = %s', (temp_deal,))
    for uid in (PRIYA, NEHA, ASHA):
        record(f"{NAMES[uid]:6} no longer sees either document (locked or not)",
               not sees(uid, gone_locked) and not sees(uid, gone_open))
    listed = as_user(ASHA, "select doc_id from rbac.deal_docs_orphaned(100)")
    listed = {r[0] for r in listed} if isinstance(listed, list) else set()
    record("clean-up lists them, not documents of existing deals",
           {gone_locked, gone_open} <= listed and kept not in listed, str(listed))
    purge = lambda d: as_user(ASHA, "select rbac.doc_purge_orphan(%s)", (d,), write=True)
    record("clean-up refuses a document whose deal exists", purge(kept) == [(False,)])
    record("clean-up removes them", purge(gone_locked) == [(True,)] and purge(gone_open) == [(True,)])

    print("\nGENERAL DOCUMENTS ARE UNCHANGED")
    rows = as_user(PRIYA, 'select count(*) from copilot_documents where "Deal_ID" is null')
    rows_admin = as_user(ASHA, 'select count(*) from copilot_documents where "Deal_ID" is null')
    record("general documents still follow the region rule", isinstance(rows, list) and isinstance(rows_admin, list)
           and rows[0][0] <= rows_admin[0][0], f"Priya {rows}, Asha {rows_admin}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true")
    a = ap.parse_args()
    db = as_user(ASHA, "select current_database()")
    if not (isinstance(db, list) and db and db[0][0] == "closemore_demo"):
        sys.exit(f"Refusing: not the demo database ({db}).")
    try:
        part1_rules()
        if a.live:
            import test_deal_documents_live
            test_deal_documents_live.run(record)
    finally:
        cleanup()
    print(f"\n{sum(RESULTS)}/{len(RESULTS)} passed")
    sys.exit(0 if all(RESULTS) else 1)


if __name__ == "__main__":
    main()
