"""P06-FLOW 1.0. Synthetic admissions brief, 2026-12-19. Compose, no external calls."""
from dataclasses import asdict, replace
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, ProgrammingError

from app.admissions import Brief, Source, Job, inventory, digest, run
from app.admissions_api import DraftAccess
from app.snapshots import COOKIE
from app.claims import claim
from app.retrieval import Document, Query, Insufficient
from compose_database import database
from impact_lab import deployed
from material_lab import change, file, materials
from postgres_lab import migrated, plan, sample, roles
from report_lab import reporting, serve


@pytest.fixture(scope="module")
def search(reporting):
    with reporting.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        db = conn.connection.driver_connection
        db.execute(plan(command.upgrade, "0004:0005"))
        assert db.execute("SELECT count(*) FROM pg_tables WHERE schemaname='p032_v1'").fetchone() == (60,)
        assert db.execute("""
            SELECT count(*),bool_and(convalidated) FROM pg_constraint
            WHERE connamespace='p032_v1'::regnamespace AND contype='f'
        """).fetchone() == (149, True)
        print("vector available:", bool(db.execute(
            "SELECT 1 FROM pg_available_extensions WHERE name='vector'").fetchall()))
    return reporting


@pytest.fixture
def accepted_input(search, file, sample):
    return seed_input(search, file, sample)


def seed_input(search, file, sample, *, pair=None):
    scope, d = file
    task, _, _ = sample
    # The final chunk is the only positive match. A different parser has an unrelated strong hit.
    d.update(release=uuid4(), attempt=uuid4(), alt=uuid4())
    first = pair[0] if pair else ("限本期基础班", (0., 1.))
    docs = {d["body"]: Document(d["chunk"], *first)}
    with search.begin() as c:
        c.execute(text("SET LOCAL search_path=p032_v1,pg_catalog,pg_temp"))
        src = Source(scope, change(c, scope, d), d["parser"])
        c.execute(text("UPDATE version_ref SET digest=:hash WHERE id=:body"),
                  dict(d, hash=digest(asdict(docs[d["body"]]))))
        rows = []
        for i in range(2, 3 if pair else 102):
            ref, key = uuid4(), uuid4()
            fields = pair[1] if pair else (("含两节答疑", (1., 0.)) if i == 101 else ("背景", (0., 1.)))
            doc = Document(key, *fields)
            docs[ref] = doc
            rows.append(dict(d, ref=ref, key=key, pos=i, hash=digest(asdict(doc))))
        c.execute(text("""
            INSERT INTO version_ref VALUES
            (:ref,:org,'04','text',gen_random_uuid(),1,:source,gen_random_uuid(),:hash,now())
        """), rows)
        c.execute(text("INSERT INTO chunk VALUES (:key,:version,:page,:parser,:pos,:ref)"), rows)
        c.execute(text("""
            INSERT INTO version_ref VALUES
            (:alt,:org,'04','parser',gen_random_uuid(),1,:source,gen_random_uuid(),'other',now())
        """), d)
        c.execute(text("INSERT INTO chunk VALUES (gen_random_uuid(),:version,:page,:alt,1,:old_body)"), d)
        q = Query("答疑", (1., 0.), key, (d["chunk"],), "XHS")
        brief = Brief((src,), d["release"], q)
        c.execute(text("""
            INSERT INTO version_ref VALUES
            (:release,:org,'04','retrieval_release',gen_random_uuid(),1,:source,gen_random_uuid(),:hash,now())
        """), dict(d, hash=digest(inventory(c, src))))
        c.execute(text("UPDATE version_ref SET digest=:hash WHERE id=:ceiling"),
                  dict(d, hash=brief.ceiling))
        c.execute(text("""
            UPDATE task_grant SET purpose='admissions',action_key='prepare_draft' WHERE id=:grant
        """), d)
        c.execute(text("UPDATE task_step SET step_key='prepare_draft' WHERE id=:step"), d)
    return Job(task, d["recovery"], d["attempt"], 2, brief), docs, d


@pytest.fixture
def active(search, accepted_input):
    job, docs, d = accepted_input
    task = job.task
    with search.begin() as c:
        assert not claim(c, task, d["recovery"], d["attempt"], 1)
        assert claim(c, task, d["recovery"], d["attempt"], 1, admissions=True)
    return job, docs, d


def test_full_set_and_recovery(search, active):
    job, docs, d = active
    rid, draft = run(search, job, docs.__getitem__)
    assert "限本期基础班，含两节答疑" in draft.copy
    assert draft.ranks.fused == ((job.brief.query.target, 2/61),)
    assert draft.basis == (d["chunk"], job.brief.query.target)
    with pytest.raises(Insufficient):
        run(search, job, lambda _: pytest.fail("duplicate read"))
    with search.begin() as c:
        sid = c.scalar(text("SELECT set_id FROM p032_v1.retrieval WHERE id=:rid"), dict(rid=rid))
        assert c.scalar(text("SELECT count(*) FROM p032_v1.allowed_member WHERE set_id=:id"), dict(id=sid)) == 101
        assert c.execute(text("""
            SELECT i.chunk_id,l.page_no FROM p032_v1.retrieval_item i
            JOIN p032_v1.allowed_member m USING(set_id,chunk_id)
            JOIN p032_v1.location l ON l.id=m.location_id
            WHERE i.retrieval_id=:id AND lane='basis' ORDER BY pos
        """), dict(id=rid)).all() == [(k, 5) for k in draft.basis]
    with pytest.raises(IntegrityError) as err, search.begin() as c:
        c.execute(text("""
            UPDATE p032_v1.retrieval_item SET chunk_id=:old_chunk WHERE retrieval_id=:rid AND lane='fused'
        """), dict(d, rid=rid))
    assert err.value.orig.sqlstate == "23503"
    with search.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
        db = c.connection.driver_connection
        marker = "SELECT tableoid,* FROM p032_v1.retrieval_item ORDER BY retrieval_id,lane,pos"
        before = db.execute(marker).fetchall()
        db.execute(plan(command.downgrade, "0005:0004"))
        assert db.execute(marker.replace("p032_v1.", "p06_search_held.")).fetchall() == before
        with pytest.raises(psycopg.errors.RaiseException, match="held retrieval"):
            db.execute(plan(command.upgrade, "0004:0005"))
        db.execute("ROLLBACK")
        db.execute(plan(command.upgrade, "0004:0005", "restore=held"))
        assert db.execute(marker).fetchall() == before
    print("60 tables / 149 FK, 101 members, 1 hit, 2 basis, 23503, 0005 recovery matched")


@pytest.mark.parametrize("fault", ["purpose", "role", "parser", "channel", "missing", "attempt"])
def test_no_read_on_scope_drift(search, active, fault):
    job, docs, d = active
    brief = job.brief
    src, = brief.sources
    with search.begin() as c:
        if fault == "role":
            c.execute(text("UPDATE p032_v1.identity_decision SET allowed=false WHERE scope_id=:role"), d)
        if fault == "missing":
            c.execute(text("DELETE FROM p032_v1.chunk WHERE id=:chunk"), d)
    if fault == "purpose":
        src = replace(src, scope=replace(src.scope, purpose="teaching"))
    if fault == "parser":
        src = replace(src, parser=d["alt"])
    if fault == "channel":
        brief = replace(brief, query=replace(brief.query, channel="DY"))
    if fault == "attempt":
        job = replace(job, attempt=uuid4())
    with pytest.raises(Insufficient):
        run(search, replace(job, brief=replace(brief, sources=(src,))), lambda _: pytest.fail("read"))


@pytest.mark.parametrize("fault", ["revoke", "regrant", "content", "nan", "rollback"])
def test_no_partial_result(search, active, fault):
    job, docs, d = active
    src, = job.brief.sources

    def reader(ref):
        if ref == d["body"]:
            if fault == "nan":
                return replace(docs[ref], vector=(float("nan"), 1.))
            if fault == "content":
                return replace(docs[ref], body="保证提分30")
            with search.begin() as c:
                if fault == "rollback":
                    c.execute(text("ALTER TABLE p032_v1.retrieval_item RENAME TO held_items"))
                else:
                    change(c, src.scope, d, 1, False)
                    if fault == "regrant":
                        change(c, src.scope, d, 2)
        return docs[ref]

    try:
        with pytest.raises(ProgrammingError if fault == "rollback" else Insufficient):
            run(search, job, reader)
    finally:
        if fault == "rollback":
            with search.begin() as c:
                c.execute(text("ALTER TABLE p032_v1.held_items RENAME TO retrieval_item"))
    with search.begin() as c:
        assert not c.scalar(text("SELECT count(*) FROM p032_v1.allowed_set WHERE release_id=:release"), d)
        state = "running" if fault == "rollback" else "invalid"
        assert c.scalar(text("SELECT status FROM p032_v1.task WHERE id=:task"), d) == state
        assert c.scalar(text("SELECT can_write FROM p032_v1.attempt WHERE id=:attempt"), d) == (state == "running")
    if fault == "rollback":
        assert run(search, job, docs.__getitem__)[1].basis[0] == d["chunk"]


def grant_draft_roles(search):
    with search.begin() as c:
        c.execute(text("SET LOCAL search_path=p032_v1,pg_catalog,pg_temp"))
        c.execute(text("""
            GRANT SELECT ON public.platform858_revision,asset,asset_version,applicability,permit_scope,
              permit_decision,version_ref,location TO lab_view,lab_worker
        """))
        c.execute(text("GRANT UPDATE(id) ON permit_scope TO lab_view,lab_worker"))
        c.execute(text("""
            CREATE TRIGGER immutable_id BEFORE UPDATE OF id ON permit_scope
              FOR EACH STATEMENT EXECUTE FUNCTION prevent_id_update()
        """))
        c.execute(text("GRANT SELECT ON chunk TO lab_worker"))
        c.execute(text("""
            GRANT INSERT ON allowed_set,allowed_source,allowed_member,retrieval,retrieval_item TO lab_worker
        """))
        c.execute(text("""
            GRANT SELECT ON allowed_set,allowed_source,allowed_member,retrieval,retrieval_item TO lab_view
        """))


def test_role_bound_loopback(search, roles, active, sample):
    job, docs, d = active
    _, _, token = sample
    grant_draft_roles(search)
    rid, draft = run(roles["lab_worker"], job, docs.__getitem__)
    access = DraftAccess(roles["lab_view"], job, draft.copy)
    path = f"/api/v1/drafts/{rid}"
    headers = {"Cookie": f"{COOKIE}={token}"}
    with serve(drafts=replace(access, copy=draft.copy+"保证提分30")) as client:
        assert client.get(path, headers=headers).status_code == 404
    with serve(drafts=access) as client:
        assert client.get(path).status_code == 401
        client.headers.update(headers)
        assert client.get("/api/v1/health/ready").json()["revision"] == "0005"
        assert client.get(f"/api/v1/drafts/{uuid4()}").status_code == 404
        res = client.get(path)
        assert res.headers["cache-control"] == "no-store"
        assert res.json()["copy"] == draft.copy
        assert [x["page_no"] for x in res.json()["basis"]] == [5, 5]
        with search.begin() as c:
            c.execute(text("REVOKE SELECT ON p032_v1.retrieval_item FROM lab_view"))
        assert client.get(path).status_code == client.get("/api/v1/health/ready").status_code == 503
        assert client.get("/api/v1/health/live").status_code == 200
        with search.begin() as c:
            c.execute(text("GRANT SELECT ON p032_v1.retrieval_item TO lab_view"))
        assert client.get(path).status_code == 200
        src, = job.brief.sources
        for rev in (1, 2):
            with search.begin() as c:
                change(c, src.scope, d, rev, rev == 2)
            response = client.get(path)
            assert response.status_code == 404 and "答疑" not in response.text
        with search.begin() as c:
            assert c.scalar(text("SELECT status FROM p032_v1.task WHERE id=:task"), d) == "succeeded"
    print("worker/view split, tampered copy blocked, 401/404/200/503/200/404/404")


def test_concurrent_replay_writes_one_round(search, active):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    job, docs, d = active
    barrier = Barrier(2, timeout=6)

    def worker():
        def read(ref):
            if ref == d["body"]:
                barrier.wait()
            return docs[ref]
        try:
            return run(search, job, read)[0]
        except Insufficient:
            return None

    with ThreadPoolExecutor(2) as pool:
        workers = [pool.submit(worker) for _ in range(2)]
        winners = [rid for f in workers if (rid := f.result(timeout=15))]
    assert len(winners) == 1
    with search.begin() as c:
        assert c.scalars(text("SELECT id FROM p032_v1.retrieval WHERE task_id=:task"), d).all() == winners
        assert c.scalar(text("SELECT status FROM p032_v1.task WHERE id=:task"), d) == "succeeded"
        assert c.scalar(text("SELECT count(*) FROM p032_v1.allowed_set WHERE release_id=:release"), d) == 1


def test_hidden_version_cannot_affect_scores(search, active):
    from app.retrieval import rank

    job, docs, d = active
    ref = d["old_body"]
    hidden = Document(d["old_chunk"], "答疑"*100, (1., 0.))
    with search.begin() as c:
        c.execute(text("UPDATE p032_v1.version_ref SET digest=:hash WHERE id=:old_body"),
                  dict(d, hash=digest(asdict(hidden))))
    expected = rank(tuple(docs.values()), job.brief.query, 5)
    assert rank((*docs.values(), hidden), job.brief.query, 5) != expected
    reads = []

    def read(key):
        reads.append(key)
        return hidden if key == ref else docs[key]

    _, draft = run(search, job, read)
    assert ref not in reads and len(reads) == 101 and draft.ranks == expected
