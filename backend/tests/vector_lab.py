"""P06.2 / VEC-SIM 1.0 / 2026-12-19. Run only on the pinned, disposable PG17 image."""
from dataclasses import asdict, replace
from uuid import uuid4

from alembic import command
import psycopg
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, DataError, ProgrammingError

from app import vector_search as pg
from app.admissions import Source, inventory, publish_index, run, digest
from app.admissions_api import DraftAccess
from app.materials import decide
from app.retrieval import Document, Insufficient, rank
from app.snapshots import COOKIE
import pytest

from compose_database import disposable_database
from postgres_lab import migrated, plan, sample, roles
from material_lab import materials, file, change
from impact_lab import deployed
from report_lab import reporting, serve
from retrieval_lab import search, accepted_input, grant_draft_roles
from app.claims import claim


@pytest.fixture(scope="module")
def database():
    yield from disposable_database(vector=True)


@pytest.fixture(scope="module")
def vectors(search):
    with search.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        db = conn.connection.driver_connection
        version, ext = db.execute("""
            SELECT current_setting('server_version'),default_version
            FROM pg_available_extensions WHERE name='vector'
        """).fetchone()
        print("PostgreSQL", version, "vector", ext)
        assert version.startswith("17.") and ext == "1.0.0"
        db.execute(plan(command.upgrade, "0005:0006"))
    return search


def test_vector_schema(vectors):
    with vectors.begin() as conn:
        db = conn.connection.driver_connection
        assert db.execute("SELECT count(*) FROM pg_tables WHERE schemaname='p032_v1'").fetchone() == (62,)
        assert db.execute("""
            SELECT count(*),bool_and(convalidated) FROM pg_constraint
            WHERE connamespace='p032_v1'::regnamespace AND contype='f'
        """).fetchone() == (152, True)


def register(c, d, frozen):
    release = uuid4()
    c.execute(text("""
        INSERT INTO p032_v1.version_ref VALUES
            (:id,:org,'04','retrieval_release',gen_random_uuid(),1,:source,gen_random_uuid(),:hash,now())
    """), dict(d, id=release, hash=digest(asdict(frozen))))
    return release


@pytest.fixture
def indexed(vectors, accepted_input, request):
    return seed_index(vectors, accepted_input, gateway=getattr(request, "param", False))


def seed_index(vectors, accepted_input, *, gateway):
    job, docs, d = accepted_input
    src, = job.brief.sources
    # Index a teaching-only edition with a strong hit. It is absent from the admissions ceiling.
    older = replace(src.scope, version=d["old_version"], purpose="teaching")
    all_docs = dict(docs)
    hidden = Document(d["old_chunk"], "答疑"*100, (1., 0.))
    all_docs[d["old_body"]] = hidden
    with vectors.begin() as c:
        permit = decide(c, older, expected=0, allow=True, person=d["person"], reason=d["why_old"])
        other = Source(older, permit, d["parser"])
        c.execute(text("""
            UPDATE p032_v1.version_ref SET kind='text',digest=:hash WHERE id=:old_body
        """), dict(d, hash=digest(asdict(hidden))))
        sources = sorted((src, other), key=lambda s: s.permit.scope)
        members = inventory(c, src)
        full = tuple(row for s in sources for row in inventory(c, s))
        assert len(full) == 102 and len(members) == 101
        frozen = pg.pin(full, all_docs, "synthetic-2d.v1", 2)
        release = register(c, d, frozen)
        assert publish_index(c, release, sources, all_docs, frozen.encoder, 2) == frozen
        subset = pg.pin(members, docs, frozen.encoder, 2)
        brief = replace(job.brief, release=release, index=subset,
                        gateway=gateway)
        c.execute(text("UPDATE p032_v1.version_ref SET digest=:hash WHERE id=:ceiling"),
                  dict(d, hash=brief.ceiling))
        assert claim(c, job.task, job.recovery, job.attempt, 1, admissions=True)
    return replace(job, brief=brief), docs, d, members


def test_exact_end_to_end(vectors, indexed, sample, roles):
    job, docs, d, members = indexed
    brief = job.brief
    seen = []

    def read(ref):
        seen.append(ref)
        return docs[ref]

    grant_draft_roles(vectors)
    with vectors.begin() as c:
        c.execute(text("GRANT SELECT ON p032_v1.index_release TO lab_worker"))
    with pytest.raises(ProgrammingError) as err:
        run(roles["lab_worker"], job, read)
    assert err.value.orig.sqlstate == "42501" and not seen
    with vectors.begin() as c:
        assert c.scalar(text("SELECT status FROM p032_v1.task WHERE id=:task"), d) == "running"
        assert not c.scalar(text("SELECT count(*) FROM p032_v1.retrieval WHERE task_id=:task"), d)
        c.execute(text("GRANT SELECT ON p032_v1.member_feature TO lab_worker"))
    rid, draft = run(roles["lab_worker"], job, read)
    assert seen == [members[0][3], members[-1][3]]
    assert rank(tuple(docs.values()), brief.query, 5) == draft.ranks
    with vectors.begin() as c:
        assert c.scalar(text("SELECT count(*) FROM p032_v1.member_feature WHERE release_id=:r"),
                        dict(r=brief.release)) == 102
        assert c.scalar(text("SELECT strategy FROM p032_v1.retrieval WHERE id=:r"),
                        dict(r=rid)) == pg.STRATEGY
        plan_rows = c.scalars(text("EXPLAIN (ANALYZE,BUFFERS,COSTS OFF,TIMING OFF) " + pg.EXACT),
                              pg.parameters(brief, members)).all()
        print(*(line for line in plan_rows if "Scan" in line or "Time:" in line), sep="\n")
        assert any("CTE Scan on eligible" in line and "rows=101" in line for line in plan_rows)
    print("102 indexed / 101 admitted / 2 texts / 1 hit / 2 citations")
    _, _, token = sample
    access = DraftAccess(roles["lab_view"], job, draft.copy)
    with serve(drafts=access) as client:
        client.headers.update({"Cookie": f"{COOKIE}={token}"})
        assert client.get("/api/v1/health/ready").json()["revision"] == "0006"
        path = f"/api/v1/drafts/{rid}"
        assert client.get(path).json()["copy"] == draft.copy
        for rev in (1, 2):
            with vectors.begin() as c:
                change(c, brief.sources[0].scope, d, rev, rev == 2)
            assert client.get(path).status_code == 404
    with pytest.raises(Insufficient):
        run(vectors, job, lambda _: pytest.fail("read stale draft"))


def test_distance_and_tie_order(vectors, indexed):
    job, docs, d, members = indexed
    q = replace(job.brief.query, vector=(3., 4.))
    brief = replace(job.brief, query=q)
    sql = pg.rank(vectors, brief, members)
    reference = rank(tuple(docs.values()), q, 5)
    assert sql.fused == reference.fused and sql.lexical == reference.lexical
    assert [key for key, _ in sql.cosine] == sorted(doc.chunk for doc in docs.values()
                                                     if doc.chunk != q.target)[:5]
    assert dict(sql.cosine) == pytest.approx(dict(reference.cosine), abs=1e-6)
    with pytest.raises(Insufficient):
        pg.rank(None, brief, ())
    print("cosine top five", [score for _, score in sql.cosine])


@pytest.mark.parametrize("fault", ["lost", "swapped", "tf", "revoked", "regranted"])
def test_no_fallback_or_text_on_drift(vectors, indexed, fault):
    job, docs, d, members = indexed
    src, = job.brief.sources
    with vectors.begin() as c:
        if fault in ("revoked", "regranted"):
            change(c, src.scope, d, 1, False)
            if fault == "regranted":
                change(c, src.scope, d, 2)
        else:
            query = {"lost": "DELETE FROM p032_v1.member_feature",
                     "swapped": "UPDATE p032_v1.member_feature SET embedding='[1,0]'",
                     "tf": "UPDATE p032_v1.member_feature SET token_count=99"}[fault]
            c.execute(text(query+" WHERE release_id=:r AND chunk_id=:key"),
                      dict(r=job.brief.release, key=members[0][0]))
    with pytest.raises(Insufficient):
        run(vectors, job, lambda _: pytest.fail("unexpected text read"))
    with vectors.begin() as c:
        assert c.scalar(text("SELECT status FROM p032_v1.task WHERE id=:task"), d) == "invalid"
        assert not c.scalar(text("SELECT count(*) FROM p032_v1.retrieval WHERE task_id=:task"), d)


@pytest.mark.parametrize("bad,sqlstate", [
    ("[0,0]", "23514"), ("[1,2,3]", "23514"), ("[NaN,1]", "22000"), ("[Infinity,1]", "22000")
])
def test_reject_invalid_storage(vectors, indexed, bad, sqlstate):
    job, _, _, members = indexed
    with pytest.raises((IntegrityError, DataError)) as err, vectors.begin() as c:
        c.execute(text("""
            UPDATE p032_v1.member_feature SET embedding=CAST(:bad AS public.vector)
            WHERE release_id=:r AND chunk_id=:id
        """), dict(bad=bad, r=job.brief.release, id=members[0][0]))
    assert err.value.orig.sqlstate == sqlstate


def test_independent_editions_and_restore(vectors, indexed):
    job, docs, d, members = indexed
    old = job.brief
    pin = replace(old.index, encoder="synthetic-2d.v2")
    with vectors.begin() as c:
        other_id = register(c, d, pin)
        assert publish_index(c, other_id, old.sources, docs, pin.encoder, 2) == pin
    other = replace(old, release=other_id, index=pin)
    assert pg.rank(vectors, old, members) == pg.rank(vectors, other, members)
    with pytest.raises(Insufficient):
        pg.rank(vectors, replace(old, release=other_id), members)
    with vectors.begin() as c:
        c.execute(text("""
            UPDATE p032_v1.member_feature SET token_count=100 WHERE release_id=:id
        """), dict(id=other_id))
    with pytest.raises(Insufficient):
        pg.rank(vectors, other, members)
    before = pg.rank(vectors, old, members)
    with vectors.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
        db = c.connection.driver_connection
        query = "SELECT tableoid,chunk_id,embedding::text FROM p032_v1.member_feature ORDER BY release_id,chunk_id"
        snapshot = db.execute(query).fetchall()
        db.execute(plan(command.downgrade, "0006:0005"))
        assert db.execute(query.replace("p032_v1.", "p06_vector_held.")).fetchall() == snapshot
        with pytest.raises(psycopg.errors.RaiseException, match="held vector"):
            db.execute(plan(command.upgrade, "0005:0006"))
        db.execute("ROLLBACK")
        db.execute(plan(command.upgrade, "0005:0006", "restore=held"))
        assert db.execute(query).fetchall() == snapshot
    assert pg.rank(vectors, old, members) == before
    print("0006 -> 0005 -> 0006 vector identities, coordinates and original ranks retained")


def register_case(vectors, scope, permit, d, items):
    # Each case owns a distinct parser and content references. Preserve local tie ordering.
    keys = sorted(doc.chunk for doc in items)
    aliases = dict(zip(keys, sorted(uuid4() for _ in keys), strict=True))
    docs = {uuid4(): replace(doc, chunk=aliases[doc.chunk]) for doc in items}
    parser = uuid4()
    src = Source(scope, permit, parser)
    with vectors.begin() as c:
        c.execute(text("SET LOCAL search_path=p032_v1,pg_catalog,pg_temp"))
        c.execute(text("""
            INSERT INTO version_ref VALUES
            (:p,:org,'04','parser',gen_random_uuid(),1,:source,gen_random_uuid(),'w11-parser',now())
        """), dict(d, p=parser))
        for pos, (ref, doc) in enumerate(docs.items(), 1):
            row = dict(d, ref=ref, key=doc.chunk, p=parser, pos=pos, hash=digest(asdict(doc)))
            c.execute(text("""
                INSERT INTO version_ref VALUES
                (:ref,:org,'04','text',gen_random_uuid(),1,:source,gen_random_uuid(),:hash,now())
            """), row)
            c.execute(text("INSERT INTO chunk VALUES (:key,:version,:page,:p,:pos,:ref)"), row)
        members = inventory(c, src)
    return aliases, docs, src, members


def test_w11_python_vs_pgvector(vectors, file):
    """Rebuild synthetic indexes for the five retrieval cases. Other controls run on both sides."""
    from app.admissions import Brief
    from app.retrieval import assemble
    from test_w11 import cases, compare, observe

    scope, d = file
    with vectors.begin() as c:
        permit = change(c, scope, d)
    observed = []

    def sql_prepare(items, query, k):
        aliases, docs, src, members = register_case(vectors, scope, permit, d, items)
        with vectors.begin() as c:
            frozen = pg.pin(members, docs, "w11.sim.v1", 2)
            release = register(c, d, frozen)
            publish_index(c, release, (src,), docs, frozen.encoder, 2)
        brief = Brief((src,), release, query, frozen)
        scores = pg.rank(vectors, brief, members, k)
        reverse = {target: origin for origin, target in aliases.items()}

        def remap(lane):
            return tuple((reverse[key], score) for key, score in lane)
        local = replace(scores, lexical=remap(scores.lexical), cosine=remap(scores.cosine),
                        fused=remap(scores.fused))
        assert local == rank(items, query, k)
        observed.append(release)
        return assemble(items, query, local)

    ids = cases()
    results = {name: {"python": observe(name, 5)} for name in ids}
    for name in ids:
        results[name]["sql"] = observe(name, 5, sql_prepare)
    assert len(set(observed)) == 5
    compare(ids, results, variants=("python", "sql"))
    print("W11-SIM K=5 Python vs PostgreSQL: 16 paired, 5 exact SQL replays, 11 control-only")


def test_single_precision_and_query_guard(vectors, indexed):
    job, docs, _, members = indexed
    for bad in ((0., 0.), (1.,), (1e-60, 0.), (float("nan"), 1.), (float("inf"), 1.), ("abc", 1.)):
        with pytest.raises(Insufficient):
            pg.rank(None, replace(job.brief, query=replace(job.brief.query, vector=bad)), members)
    query = replace(job.brief.query, vector=(0.381234567, 0.676543219))
    brief = replace(job.brief, query=query)
    reference = rank(tuple(docs.values()), query, 5)
    actual = pg.rank(vectors, brief, members)
    assert reference.fused == actual.fused
    error = max(abs(score - dict(reference.cosine)[key]) for key, score in actual.cosine)
    print("fractional query, max cosine error", error)
    assert error < 1e-6
