"""Synthetic CALL-SIM 1.0, 2026-12-19. Only temporary local PG17; no model network."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from uuid import uuid4

from alembic import command
import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, ProgrammingError

from app import gateway as gw
from app.admissions import run
from app.admissions_api import DraftAccess
from app.call_ledger import Conflict, balance, configure, record_usage
from app.metering import Cost, Packet, Usage
from app.retrieval import Insufficient
from app.snapshots import COOKIE
from vector_lab import vectors, database, indexed
from postgres_lab import migrated, plan, sample, roles
from material_lab import materials, file, change
from impact_lab import deployed
from report_lab import reporting, serve
from retrieval_lab import search, accepted_input, grant_draft_roles

pytestmark = pytest.mark.parametrize("indexed", [True], indirect=True)


@pytest.fixture(scope="module")
def service(vectors, roles):
    with vectors.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        db = conn.connection.driver_connection
        db.execute(plan(command.upgrade, "0006:0007"))
        assert db.execute("SELECT count(*) FROM pg_tables WHERE schemaname='p032_v1'").fetchone() == (73,)
        assert db.execute("""
            SELECT count(*),bool_and(convalidated) FROM pg_constraint
            WHERE connamespace='p032_v1'::regnamespace AND contype='f'
        """).fetchone() == (169, True)
    grant_draft_roles(vectors)
    with vectors.begin() as c:
        c.execute(text("SET LOCAL search_path=p032_v1,pg_catalog,pg_temp"))
        c.execute(text("""
            GRANT SELECT ON index_release,member_feature,allowed_set,allowed_member,allowed_source,
                retrieval,retrieval_item,task_budget,step_budget TO lab_worker
        """))
        c.execute(text("""
            GRANT INSERT,SELECT ON logical_action,model_call,call_input,call_event,budget_check,
                budget_hold,usage_entry,candidate_handoff,retry_decision TO lab_worker
        """))
        c.execute(text("GRANT UPDATE(released) ON model_call TO lab_worker"))
        c.execute(text("GRANT UPDATE(accepted_ref) ON candidate_handoff TO lab_worker"))
        c.execute(text("GRANT SELECT ON candidate_handoff TO lab_view"))
    return roles["lab_worker"]


def setup(vectors, service, indexed, task_cap=Cost(5,4096,1000), step_cap=Cost(4,4096,600)):
    job, docs, _, _ = indexed
    with vectors.begin() as c:
        configure(c, job.task.task, job.task.step, task_cap, step_cap)
    return gw.prepare(service, job, docs.__getitem__)


def begin(service, request):
    ticket = gw.reserve(service, request, uuid4())
    assert ticket and gw.advance(service, request, ticket, "sent")
    assert gw.advance(service, request, ticket, "accepted")
    return ticket


def test_end_to_end_and_missing_tail(vectors, service, indexed, sample, roles):
    req = setup(vectors, service, indexed)
    job, docs, d, _ = indexed
    with pytest.raises(Insufficient):
        run(service, job, docs.__getitem__)
    ticket = begin(service, req)
    assert not gw.advance(service, req, ticket, "accepted")
    out = gw.execute_fixture(service, req, ticket)
    with pytest.raises(Conflict):
        gw.execute_fixture(service, req, ticket)
    for packet in (Packet(1,120), Packet(2,250), Packet(2,250)):
        assert record_usage(service, ticket.call, packet) == Usage(400,None,"pending")
    j = gw.stage(service, req, ticket, out)
    assert gw.stage(service, req, ticket, out) == j
    url = f"/api/v1/drafts/{ticket.retrieval}"
    with serve(drafts=DraftAccess(roles["lab_view"], job, out)) as client:
        assert client.get("/api/v1/health/ready").json()["revision"] == "0007"
        client.headers.update({"Cookie": f"{COOKIE}={sample[2]}"})
        assert client.get(url).status_code == 404
        receipt = uuid4()
        assert gw.acknowledge(service, req, ticket, out, j, receipt)
        assert not gw.acknowledge(service, req, ticket, out, j, receipt)
        with pytest.raises(Conflict):
            gw.acknowledge(service, req, ticket, out, j, uuid4())
        assert client.get(url).json()["copy"] == out
        with vectors.begin() as c:
            change(c, job.brief.sources[0].scope, d, 1, False)
        assert client.get(url).status_code == 404
    assert gw.inspect_call(service, ticket.call)["usage"].charged == 400
    for _ in range(2):
        assert record_usage(service, ticket.call, Packet(3,320,True)) == Usage(320,320,"settled")
    with service.begin() as c:
        assert balance(c, job.task.task, job.task.step).used == (Cost(1,len(req.payload),320),)*2
    print("C7/R7/J7: original handoff only, 404 -> 200 -> 404, 400 held -> 320 actual")


def test_unknown_resume_without_second_entry(vectors, service, indexed):
    req = setup(vectors, service, indexed)
    ticket = begin(service, req)
    assert gw.advance(service, req, ticket, "started")
    assert gw.timeout(service, ticket.call)
    assert not gw.timeout(service, ticket.call)
    assert gw.inspect_call(service, ticket.call)["state"] == "unknown"
    with pytest.raises(Insufficient):
        gw.reserve(service, req, uuid4())
    with pytest.raises(Conflict):
        gw.stage(service, req, ticket, req.draft.copy)
    service.dispose()
    assert gw.receipt(service, ticket.call, req.draft.copy)
    assert not gw.receipt(service, ticket.call, req.draft.copy)
    with pytest.raises(Conflict):
        gw.receipt(service, ticket.call, None)
    j = gw.stage(service, req, ticket, req.draft.copy)
    assert gw.inspect_call(service, ticket.call)["handoff"] == j
    assert gw.acknowledge(service, req, ticket, req.draft.copy, j, uuid4())
    assert gw.inspect_call(service, ticket.call)["state"] == "succeeded"
    with vectors.begin() as c:
        assert c.scalar(text("SELECT count(*) FROM p032_v1.model_call WHERE step_id=:step"), indexed[2]) == 1


@pytest.mark.parametrize("mode", ["delta","cumulative"])
def test_late_metering_and_freeze(vectors, service, indexed, mode):
    req = replace(setup(vectors, service, indexed), mode=mode)
    ticket = begin(service, req)
    gw.execute_fixture(service, req, ticket)
    def report(seq, n, final=False):
        return record_usage(service, ticket.call, Packet(seq,n,final))
    assert report(1,120).charged == report(3,70 if mode == "delta" else 320,True).charged == 400
    assert report(2,130 if mode == "delta" else 250).actual == 320
    assert report(2,260).state == "conflict"
    assert gw.reserve(service, replace(req, slot="review",limit=100), uuid4()) is None
    with pytest.raises(Conflict):
        gw.stage(service, req, ticket, req.draft.copy)


@pytest.mark.parametrize("level", ["task","step","duplicate"])
def test_concurrent_reservation(vectors, service, indexed, level):
    req = setup(vectors, service, indexed, Cost(4,4096,600 if level=="task" else 1000),
                Cost(4,4096,600 if level=="step" else 1000))
    barrier = Barrier(2, timeout=8)
    def submit(slot):
        barrier.wait()
        return gw.reserve(service, replace(req, slot=slot), uuid4())
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(submit, ["draft","draft" if level=="duplicate" else "review"]))
    assert len(set(results)-{None}) == 1
    assert (None in results) == (level != "duplicate")
    with service.begin() as c:
        assert balance(c, req.job.task.task,req.job.task.step).used[0].output_units == 400


def test_failed_retry_triple_click(vectors, service, indexed):
    req = setup(vectors, service, indexed)
    job = req.job
    ticket = begin(service, req)
    assert gw.advance(service, req, ticket, "started")
    with pytest.raises(Conflict):
        gw.approve_retry(service, req, ticket, job.task.person)
    assert gw.receipt(service, ticket.call, None)
    with pytest.raises(Insufficient):
        gw.approve_retry(service, req, ticket, uuid4())
    with pytest.raises(Conflict):
        gw.approve_retry(service, req, ticket, job.task.person)  # 400 + 400 > 600
    assert record_usage(service, ticket.call, Packet(1,120,True)).charged == 120
    barrier = Barrier(3, timeout=8)
    def click(_):
        barrier.wait()
        return gw.approve_retry(service, req, ticket, job.task.person)
    with ThreadPoolExecutor(max_workers=3) as pool:
        retries = set(pool.map(click, range(3)))
    assert len(retries) == 1
    new_job = retries.pop()
    assert new_job.attempt != job.attempt
    with pytest.raises(Insufficient):
        gw.reserve(service, req, uuid4())
    new = replace(req, job=new_job)
    with pytest.raises(Conflict):
        gw.reserve(service, replace(new, limit=300), uuid4())
    next_ticket = begin(service, new)
    out = gw.execute_fixture(service, new, next_ticket)
    j = gw.stage(service, new, next_ticket, out)
    assert gw.acknowledge(service, new, next_ticket, out, j, uuid4())
    with service.begin() as c:
        assert balance(c, job.task.task, job.task.step).used[0].output_units == 520
        assert c.execute(text("""
            SELECT count(*),count(DISTINCT action_id),count(DISTINCT attempt_id)
            FROM p032_v1.model_call WHERE step_id=:step
        """), indexed[2]).one() == (2,1,2)
    print("three approvals -> one new attempt, original action, two calls, held 120 + 400")


@pytest.mark.parametrize("fault", ["missing_hold","overrun","input","wrong_output","revocation"])
def test_block_corrupt_handoff(vectors, service, indexed, fault):
    req = setup(vectors, service, indexed)
    ticket = begin(service, req)
    assert gw.advance(service, req, ticket, "started")
    output = req.draft.copy + ("保证提分30" if fault == "wrong_output" else "")
    assert gw.receipt(service, ticket.call, output)
    with vectors.begin() as c:
        if fault == "missing_hold":
            c.execute(text("DELETE FROM p032_v1.budget_hold WHERE call_id=:id"), dict(id=ticket.call))
        elif fault == "input":
            c.execute(text("DELETE FROM p032_v1.call_input WHERE call_id=:id AND pos=1"), dict(id=ticket.call))
        elif fault == "revocation":
            change(c, req.job.brief.sources[0].scope, indexed[2], 1, False)
    usage = record_usage(service, ticket.call, Packet(1,430 if fault=="overrun" else 320,True))
    if fault in {"missing_hold","overrun"}:
        assert usage.state == fault and usage.charged >= 400
        assert gw.reserve(service, replace(req, slot="review",limit=50), uuid4()) is None
    with pytest.raises((Conflict, Insufficient)):
        gw.stage(service, req, ticket, output)
    assert gw.inspect_call(service, ticket.call)["handoff"] is None


def test_missing_budget_write_rolls_back(vectors, service, indexed):
    req = setup(vectors, service, indexed)
    with vectors.begin() as c:
        c.execute(text("REVOKE INSERT ON p032_v1.budget_hold FROM lab_worker"))
    try:
        with pytest.raises(ProgrammingError) as err:
            gw.reserve(service, req, uuid4())
        assert err.value.orig.sqlstate == "42501"
        with service.begin() as c:
            for table in ("logical_action","model_call","budget_check","retrieval"):
                assert c.scalar(text(f"SELECT count(*) FROM p032_v1.{table} WHERE step_id=:step"),indexed[2]) == 0
    finally:
        with vectors.begin() as c:
            c.execute(text("GRANT INSERT ON p032_v1.budget_hold TO lab_worker"))
    assert gw.reserve(service, req, uuid4())


def test_unknown_survives_schema_recovery(vectors, service, indexed):
    req = setup(vectors, service, indexed)
    ticket = begin(service, req)
    assert gw.timeout(service, ticket.call)
    before = gw.inspect_call(service,ticket.call)
    assert before["state"] == "unknown" and before["events"] == {"sent","accepted","timeout"}
    with vectors.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
        db = c.connection.driver_connection
        db.execute(plan(command.downgrade, "0007:0006"))
        with pytest.raises(psycopg.errors.RaiseException, match="held call"):
            db.execute(plan(command.upgrade, "0006:0007"))
        db.execute("ROLLBACK")
        db.execute(plan(command.upgrade, "0006:0007", "restore=held"))
    assert gw.inspect_call(service, ticket.call) == before
    with pytest.raises(Insufficient):
        gw.advance(service, req, ticket, "started")
    with pytest.raises(Conflict):
        gw.approve_retry(service, req, ticket, req.job.task.person)
    print("0007 restored: acceptance with no start stays unknown, output reservation retained")


def test_late_result_still_metered_after_revocation(vectors, service, indexed):
    req = setup(vectors, service, indexed)
    ticket = begin(service, req)
    assert gw.advance(service, req, ticket, "started")
    assert not gw.close_revoked(service, req.job)
    assert gw.timeout(service, ticket.call)
    with vectors.begin() as c:
        src = req.job.brief.sources[0]
        change(c, src.scope, indexed[2], 1, False)
        change(c, src.scope, indexed[2], 2)
    assert gw.close_revoked(service, req.job)
    assert not gw.close_revoked(service, req.job)
    assert gw.receipt(service, ticket.call, req.draft.copy)
    assert record_usage(service, ticket.call, Packet(1,320,True)).actual == 320
    with pytest.raises(Insufficient):
        gw.stage(service, req, ticket, req.draft.copy)
    status = gw.inspect_call(service, ticket.call)
    assert status["state"] == "invalid" and status["handoff"] is None


def test_revoke_between_result_and_ack(vectors, service, indexed):
    req = setup(vectors, service, indexed)
    ticket = begin(service, req)
    output = gw.execute_fixture(service, req, ticket)
    handoff = gw.stage(service, req, ticket, output)
    with vectors.begin() as c:
        change(c, req.job.brief.sources[0].scope, indexed[2], 1, False)
    with pytest.raises(Insufficient):
        gw.acknowledge(service, req, ticket, output, handoff, uuid4())
    assert gw.close_revoked(service, req.job)
    assert not gw.inspect_call(service,ticket.call)["acknowledged"]


def test_cross_step_totals_and_composite_keys(vectors, service, indexed):
    from app.metering import fits
    req = setup(vectors, service, indexed)
    ticket = gw.reserve(service, req, uuid4())
    assert gw.reserve(service, req, uuid4()) == ticket
    with pytest.raises(Conflict):
        gw.reserve(service, replace(req, mode="delta"), uuid4())
    d = dict(indexed[2], sibling=uuid4(), other_attempt=uuid4(), call=ticket.call)
    with vectors.begin() as c:
        c.execute(text("INSERT INTO p032_v1.task_step VALUES (:sibling,:task,'another')"), d)
        c.execute(text("INSERT INTO p032_v1.attempt VALUES (:other_attempt,:sibling,:recovery,1,false)"), d)
        configure(c, d["task"], d["sibling"], Cost(5,4096,1000), Cost(4,4096,800))
        book = balance(c, d["task"], d["sibling"])
        assert book.used == (Cost(1,len(req.payload),400), Cost(0,0,0))
        assert not fits(book.limits, book.used, Cost(1,30,700))
        assert fits(book.limits, book.used, Cost(1,30,600))
    with pytest.raises(IntegrityError) as err, vectors.begin() as c:
        c.execute(text("UPDATE p032_v1.model_call SET attempt_id=:other_attempt WHERE id=:call"), d)
    assert err.value.orig.sqlstate == "23503"


def test_no_dispatch_if_scope_changed_or_receipt_lost(vectors, service, indexed):
    req = setup(vectors, service, indexed)
    ticket = gw.reserve(service, req, uuid4())
    assert gw.advance(service, req, ticket, "sent")
    assert gw.timeout(service, ticket.call)
    with pytest.raises(Insufficient):
        gw.advance(service, req, ticket, "accepted")
    with pytest.raises(Conflict):
        record_usage(service, ticket.call, Packet(1,0,True))
    assert gw.inspect_call(service,ticket.call)["usage"] == Usage(400,None,"pending")


def test_dump_restore_unknown_on_private_database(vectors, service, indexed):
    import re
    import secrets
    import subprocess
    from sqlalchemy import create_engine
    from postgres_lab import docker

    req = setup(vectors, service, indexed)
    ticket = begin(service, req)
    gw.advance(service, req, ticket, "started")
    record_usage(service,ticket.call,Packet(1,250))
    gw.timeout(service,ticket.call)
    snapshot = gw.inspect_call(service,ticket.call)
    db = vectors.url.database
    assert re.fullmatch("lab858_[0-9a-f]{16}", db)
    cid = docker("ps","--no-trunc","-q","--filter","label=com.docker.compose.project="+db)
    assert re.fullmatch("[a-f0-9]{64}", cid)

    def inside(*command, data=None):
        return subprocess.run(["docker","exec","-i","-u","postgres",cid,*command],
                              input=data,capture_output=True,check=True,timeout=35).stdout

    archive = inside("pg_dump","-Fc","--no-owner","--no-privileges","-d",db)
    assert archive.startswith(b"PGDMP")
    restored = "hold_" + secrets.token_hex(8)
    inside("createdb",restored)
    inside("pg_restore","--single-transaction","--exit-on-error","--no-owner","--no-privileges",
           "-d",restored,data=archive)
    target = create_engine(vectors.url.set(database=restored),hide_parameters=True)
    try:
        with target.begin() as c:
            assert c.scalar(text("SELECT current_database()")) == restored
            c.execute(text("UPDATE p032_v1.web_session SET revoked_at=now() WHERE revoked_at IS NULL"))
            c.execute(text("UPDATE p032_v1.attempt SET can_write=false WHERE can_write"))
            assert c.scalar(text("SELECT extversion FROM pg_extension WHERE extname='vector'")) == "1.0.0"
        assert gw.inspect_call(target,ticket.call) == snapshot
        assert snapshot["usage"] == Usage(400,None,"pending")
        with pytest.raises(Insufficient):
            gw.reserve(target,req,uuid4())
        print("new isolated DB: vector restored, writers disabled, unknown call held at 400")
    finally:
        target.dispose()


def test_recovery_guide_separates_delivery_from_meter(vectors, service, indexed):
    req = setup(vectors, service, indexed)
    ticket = begin(service, req)
    gw.advance(service, req, ticket, "started")
    gw.timeout(service, ticket.call)
    assert gw.recovery_plan(service,ticket.call)["action"] == "check_original"
    gw.receipt(service,ticket.call,req.draft.copy)
    assert gw.recovery_plan(service,ticket.call)["action"] == "check_candidate"
    j = gw.stage(service,req,ticket,req.draft.copy)
    assert gw.recovery_plan(service,ticket.call)["action"] == "check_receiver"
    gw.acknowledge(service,req,ticket,req.draft.copy,j,uuid4())
    plan = gw.recovery_plan(service,ticket.call)
    assert (plan["action"],plan["meter"],plan["charged"]) == ("done","pending",400)
    record_usage(service,ticket.call,Packet(1,320,True))
    record_usage(service,ticket.call,Packet(1,321,True))
    assert gw.recovery_plan(service,ticket.call)["action"] == "audit_meter"


@pytest.mark.parametrize("fault", ["call_limit","input_bytes","zero","mismatched_ticket"])
def test_guardrails_before_start(vectors, service, indexed, fault):
    req = setup(vectors,service,indexed,task_cap=Cost(1,4096,1000))
    if fault == "zero":
        with pytest.raises(Insufficient):
            gw.reserve(service,replace(req,limit=0),uuid4())
        return
    if fault == "input_bytes":
        with vectors.begin() as c:
            c.execute(text("UPDATE p032_v1.step_budget SET input_bytes=:n WHERE step_id=:step"),
                      dict(n=len(req.payload)-1,step=req.job.task.step))
        assert gw.reserve(service,req,uuid4()) is None
        return
    ticket = gw.reserve(service, req, uuid4())
    if fault == "call_limit":
        assert gw.reserve(service,replace(req,slot="review",limit=100),uuid4()) is None
    else:
        with pytest.raises(Conflict):
            gw.advance(service,req,replace(ticket,call=uuid4()),"sent")
    assert not gw.inspect_call(service,ticket.call)["events"]
