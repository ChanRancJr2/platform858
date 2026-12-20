"""P06.7. Disposable PG, synthetic drafts, no LLM or remote tracing."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from time import perf_counter
from uuid import uuid4

from langgraph.checkpoint.postgres import PostgresSaver
import psycopg
from psycopg.rows import dict_row
import pytest
from sqlalchemy import text

from app import gateway as gw
from app.agent_review import review
from app.admissions_api import DraftAccess
from app.call_ledger import Conflict
from app.metering import Cost
from app.retrieval import Insufficient
from app.snapshots import COOKIE
from call_lab import begin, service, setup
from vector_lab import vectors, database, indexed
from postgres_lab import migrated, sample, roles
from material_lab import materials, file, change
from impact_lab import deployed
from report_lab import reporting, serve
from retrieval_lab import search, accepted_input

pytestmark = pytest.mark.parametrize("indexed", [True], indirect=True)


@contextmanager
def store(engine):
    u = engine.url
    with psycopg.connect(host=u.host, port=u.port, dbname=u.database, user=u.username,
                         password=u.password, autocommit=True, row_factory=dict_row,
                         prepare_threshold=0, connect_timeout=3) as conn:
        conn.execute("SET search_path=agent_lab,pg_catalog")
        yield PostgresSaver(conn)


@pytest.fixture(scope="module", autouse=True)
def schema(vectors, service):
    with vectors.begin() as c:
        c.execute(text("CREATE SCHEMA agent_lab"))
    with store(vectors) as saver:
        saver.setup()
        saver.setup()
    with vectors.begin() as c:
        c.execute(text("GRANT USAGE ON SCHEMA agent_lab TO lab_worker"))
        c.execute(text("""GRANT SELECT,INSERT,UPDATE ON agent_lab.checkpoints,
                        agent_lab.checkpoint_blobs,agent_lab.checkpoint_writes TO lab_worker"""))
        assert not c.scalar(text("SELECT has_schema_privilege('lab_worker','agent_lab','CREATE')"))
        assert not c.scalar(text("SELECT has_schema_privilege('lab_view','agent_lab','USAGE')"))
    yield
    with vectors.begin() as c:
        c.execute(text("DROP SCHEMA agent_lab CASCADE"))
        assert c.scalar(text("SELECT to_regnamespace('agent_lab')")) is None
        assert c.scalar(text("SELECT count(*) FROM pg_tables WHERE schemaname='p032_v1'")) == 73


def run(engine, req, **kw):
    with store(engine) as saver:
        return review(engine, saver, req, **kw)


@pytest.mark.parametrize("action", ["lookup_version", "check_evidence", "request_input"])
def test_same_case(vectors, service, indexed, action):
    req = setup(vectors, service, indexed)
    version = req.job.brief.sources[0].scope.version
    given = None if action == "request_input" else version
    fixed = review(service, None, req, version=given)
    dynamic = run(service, req, action=action, version=given)
    assert fixed[0] == dynamic[0] == ("verified" if given else "needs_input")
    assert run(service, req, action=action, version=given) == dynamic
    if not given:
        assert review(service, None, req, version=version) == run(
            service, req, checkpoint=dynamic[1], version=version) == ("verified", None)
    with vectors.begin() as c:
        assert not c.scalar(text("SELECT count(*) FROM p032_v1.model_call WHERE step_id=:step"), indexed[2])
        for row in c.execute(text("SELECT blob FROM agent_lab.checkpoint_blobs WHERE blob IS NOT NULL")):
            assert req.draft.copy.encode() not in bytes(row.blob)


def test_reconnect_and_double_resume(vectors, service, indexed, roles, sample):
    req = setup(vectors, service, indexed)
    version = req.job.brief.sources[0].scope.version
    _, checkpoint = run(service, req, action="request_input")
    service.dispose()

    def resume(_):
        try:
            return run(service, req, checkpoint=checkpoint, version=version)[0]
        except Conflict:
            return "stale"

    start = perf_counter()
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(resume, range(2))) == ["stale", "verified"]
    print("concurrent resume ms", round(1000 * (perf_counter() - start)))
    ticket = begin(service, req)
    assert gw.reserve(service, req, uuid4()) == ticket
    out = gw.execute_fixture(service, req, ticket)
    handoff = gw.stage(service, req, ticket, out)
    assert gw.acknowledge(service, req, ticket, out, handoff, uuid4())
    with serve(drafts=DraftAccess(roles["lab_view"], req.job, out)) as client:
        client.headers.update({"Cookie": f"{COOKIE}={sample[2]}"})
        assert client.get(f"/api/v1/drafts/{ticket.retrieval}").json()["copy"] == out


def test_bad_proposals_and_replay(vectors, service, indexed):
    req = setup(vectors, service, indexed)
    version = req.job.brief.sources[0].scope.version
    for tool in ("publish", "approve", "lookup_version", "check_evidence", {"name": "publish"}):
        with pytest.raises(Insufficient):
            run(service, req, action=tool, version=uuid4())
    _, cursor = run(service, req, action="request_input")
    with pytest.raises(Conflict):
        run(service, req, checkpoint=str(uuid4()), version=version)
    with pytest.raises(Insufficient):
        run(service, req, checkpoint=cursor, version=indexed[2]["old_version"])
    with pytest.raises(Insufficient):
        run(service, replace(req, job=replace(req.job, attempt=uuid4())), checkpoint=cursor, version=version)
    with pytest.raises(Conflict):
        run(service, replace(req, limit=req.limit-1), checkpoint=cursor, version=version)
    with vectors.begin() as c:
        scope = req.job.brief.sources[0].scope
        change(c, scope, indexed[2], 1, False)
        change(c, scope, indexed[2], 2)
    with pytest.raises(Insufficient):
        run(service, req, checkpoint=cursor, version=version)


def test_budget(vectors, service, indexed):
    req = setup(vectors, service, indexed, step_cap=Cost(1, 2, 3))
    assert run(service, req, action="request_input") == ("over_budget", None)


def test_pending_then_unknown(vectors, service, indexed):
    req = setup(vectors, service, indexed)
    _, cursor = run(service, req, action="request_input")
    version = req.job.brief.sources[0].scope.version
    ticket = begin(service, req)
    assert run(service, req, checkpoint=cursor, version=version) == ("reconcile", None)
    assert gw.timeout(service, ticket.call)
    with pytest.raises(Insufficient):
        run(service, req, checkpoint=cursor, version=version)
    assert gw.inspect_call(service, ticket.call)["state"] == "unknown"


def test_monthly_rehearsal(vectors, indexed):
    from app.cloud_rehearsal import Plan, estimate, reserve, settle

    plan = Plan()
    limit = 24_000_000
    old = uuid4()
    with vectors.begin() as c:
        c.execute(text("""CREATE TABLE agent_lab.sim_spend(
            action uuid PRIMARY KEY, period date NOT NULL,
            held bigint NOT NULL CHECK(held>0), paid bigint CHECK(paid>=0))"""))
        c.execute(text("""CREATE TABLE agent_lab.sim_policy(
            singleton boolean PRIMARY KEY CHECK(singleton), monthly bigint NOT NULL,
            warn_percent int NOT NULL, stop_percent int NOT NULL)"""))
        assert not reserve(c, uuid4(), plan, simulate=True)
        c.execute(text("INSERT INTO agent_lab.sim_policy VALUES(true,30000000,70,80)"))
        c.execute(text("""INSERT INTO agent_lab.sim_spend
            VALUES (:key, DATE '2000-01-01',:held,NULL)"""),
            {"key": old, "held": limit - estimate(plan)})

    def claim(key):
        with vectors.begin() as c:
            return reserve(c, key, plan, simulate=True)

    actions = [uuid4(), uuid4()]
    with ThreadPoolExecutor(2) as pool:
        flags = list(pool.map(claim, actions))
    assert sorted(flags) == [False, True]
    winner = actions[flags.index(True)]
    with vectors.begin() as c:
        assert settle(c, old, 0) == settle(c, old, 0) == "settled"
        with pytest.raises(ValueError):
            settle(c, old, 1)
        assert not reserve(c, winner, plan, simulate=True)
        assert settle(c, winner, limit + 1) == "overrun"
    assert not claim(uuid4())
    with vectors.begin() as c:
        c.execute(text("UPDATE agent_lab.sim_policy SET monthly=50000000"))
    assert claim(uuid4())
    with vectors.begin() as c:
        c.execute(text("UPDATE agent_lab.sim_policy SET monthly=10000000"))
    assert not claim(uuid4())


def test_cloud_shape_pgvector(vectors, indexed):
    import json
    from app import cloud_contracts as cloud
    from test_cloud_contracts import batch

    query, a, b = cloud.verify(cloud.EMBED, batch()).result
    with vectors.begin() as c:
        c.execute(text("""CREATE TEMP TABLE cloud_features(
            encoder text, id int, v public.vector(512)) ON COMMIT DROP"""))
        for i, vec in enumerate((a, b)):
            c.execute(text("INSERT INTO cloud_features VALUES (:e,:i,CAST(:v AS public.vector))"),
                      {"i": i, "v": json.dumps(vec), "e": cloud.ENCODER})
        c.execute(text("INSERT INTO cloud_features SELECT 'legacy',-1,v FROM cloud_features WHERE id=0"))
        ids = c.scalars(text("""SELECT id FROM cloud_features WHERE encoder=:e
            ORDER BY v OPERATOR(public.<=>) CAST(:q AS public.vector), id"""),
            {"q": json.dumps(query), "e": cloud.ENCODER}).all()
        assert ids == [0, 1]
