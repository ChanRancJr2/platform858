"""Isolated release verification for first.v1 and database recovery."""
import os
import re
import secrets
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
from threading import Thread
from uuid import uuid4

import httpx
import psycopg
import pytest
import uvicorn
from alembic import command
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError, ProgrammingError

from app.learning import calculate
from app.learning_api import LearningAccess
from app.main import create_app
from app.reports import PublicationConflict, Series, publish, report
from app.snapshots import COOKIE
from compose_database import database
from impact_lab import deployed
from material_lab import materials
from postgres_lab import ROOT, docker, migrated, plan, roles, sample
from test_learning import END, attempt


@pytest.fixture(scope="module")
def reporting(deployed):
    with deployed.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        db = conn.connection.driver_connection
        db.execute(plan(command.upgrade, "0003:0004"))
        assert db.execute("SELECT count(*) FROM pg_tables WHERE schemaname='p032_v1'").fetchone() == (55,)
        assert db.execute("""
            SELECT count(*),bool_and(convalidated) FROM pg_constraint
            WHERE connamespace='p032_v1'::regnamespace AND contype='f'
        """).fetchone() == (137, True)
    return deployed


def other(conn, d, teacher):
    token = secrets.token_urlsafe(32)
    fields = {k: uuid4() for k in ("person","account","scope","role","member")}
    fields.update(org=d["org"], permission=d["permission"], course=d["group_key"],
                  role_key=d["teacher_role"] if teacher else uuid4(),
                  digest=sha256(token.encode()).hexdigest())
    for sql in [
        "INSERT INTO person VALUES (:person,:org,gen_random_uuid())",
        "INSERT INTO account VALUES (:account,:org,:person,1)",
        """INSERT INTO web_session VALUES
           (gen_random_uuid(),:account,:digest,1,now(),now()+interval '1 hour',now()+interval '2 hours',NULL)""",
        """INSERT INTO identity_scope (id,kind,person_id,account_id,scope_key) VALUES
           (:scope,'account',:person,:account,:account),(:role,'role',:person,:account,:role_key),
           (:member,'member',:person,NULL,:course)""",
        """INSERT INTO identity_decision (scope_id,rev,allowed,valid_from,actor_id,basis_ref,recorded_at)
           SELECT id,1,true,now(),:person,:permission,now() FROM identity_scope WHERE person_id=:person""",
        "UPDATE identity_scope SET current_rev=1 WHERE person_id=:person"
    ]:
        conn.execute(text(sql), fields)
    return token


@pytest.fixture
def setup(reporting, sample):
    _, d, token = sample
    series = Series(uuid4(), d["org"], d["person"], d["group_key"], d["env"], "KP-032", END)
    d.update(scope=uuid4(), rule=uuid4(), teacher_role=uuid4(), series=series.id,
             scope_digest=series.scope_digest)
    with reporting.begin() as conn:
        conn.execute(text("SET LOCAL search_path=p032_v1,pg_catalog,pg_temp"))
        conn.execute(text("INSERT INTO scope_object VALUES (:group_key,:org,'class','sim-course')"), d)
        conn.execute(text("""
            INSERT INTO version_ref VALUES
              (:scope,:org,'03','report_scope',:series,1,:source,gen_random_uuid(),:scope_digest,now()),
              (:rule,:org,'03','first.v1',:series,1,:source,gen_random_uuid(),'first.v1',now())
        """), d)
        conn.execute(text("INSERT INTO report_series VALUES (:series,:org,'first.v1',:scope,:rule,'K')"), d)
        d.update(student=token, teacher=other(conn, d, True), operator=other(conn, d, False))
    return LearningAccess(reporting, series, "K024", d["teacher_role"]), d


def send(access, rows=None, *, key=None, rev=0, size=None):
    if rows is None:
        rows = [attempt(i, person=access.series.learner) for i in range(24)]
    return publish(access.engine, access.series, key or uuid4(), rows, expected_rev=rev,
                   expected_rows=len(rows) if size is None else size,
                   record_end=END+timedelta(hours=rev))


def test_rollback_preserves_report(reporting, setup):
    access, _ = setup
    snap, _ = send(access)
    with reporting.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        db = conn.connection.driver_connection
        db.execute(plan(command.downgrade, "0004:0003"))
        assert not access.ready()
        with pytest.raises(psycopg.errors.RaiseException, match="held report"):
            db.execute(plan(command.upgrade, "0003:0004"))
        db.execute("ROLLBACK")
        db.execute(plan(command.upgrade, "0003:0004", "restore=held"))
    with reporting.begin() as conn:
        assert report(conn, access.series)["snapshot"] == str(snap)
    print("55 tables, 137 FK, 0004 -> 0003 -> 0004, snapshot preserved")


def test_quarantine_and_replay(reporting, setup):
    access, _ = setup
    key = uuid4()
    first = send(access, key=key)
    assert send(access, key=key) == first
    with pytest.raises(PublicationConflict):
        send(access, [], key=key)
    rejected = uuid4()
    assert send(access, [], key=rejected, rev=1, size=24) == (None, "row_count")
    assert send(access, [attempt(0)], rev=1) == (None, "foreign_scope")
    with reporting.begin() as conn:
        assert conn.scalar(text("""
            SELECT count(*) FROM p032_v1.learning_batch
            WHERE series_id=:series AND source_rows IS NULL AND snapshot_id IS NULL
        """), dict(series=access.series.id)) == 2
        assert report(conn, access.series)["correct"] == 15
    print("2 isolated imports, last published snapshot retained")


def test_concurrent_release(reporting, setup):
    access, _ = setup
    def contender(_):
        try:
            return bool(send(access)[0])
        except PublicationConflict:
            return False
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(contender, range(2))) == [False, True]
    with reporting.begin() as conn:
        assert conn.scalar(text("""
            SELECT count(*) FROM p032_v1.report_snapshot WHERE series_id=:id
        """), dict(id=access.series.id)) == 1


def test_cannot_publish_partial_snapshot(reporting, setup):
    access, _ = setup
    original = send(access)[0]
    wrong = replace(access, series=replace(access.series, environment=uuid4()))
    with pytest.raises(IntegrityError):
        send(wrong, rev=1)
    with reporting.begin() as conn:
        assert report(conn, access.series)["snapshot"] == str(original)
        assert conn.scalar(text("""
            SELECT count(*) FROM p032_v1.version_ref WHERE object_id=:id
            AND kind IN ('learning_export','learning_result')
        """), dict(id=access.series.id)) == 2
    assert send(access, rev=1)[0] != original


@contextmanager
def serve(access=None, *, drafts=None, campaign=None, desk=None):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        if desk is not None:
            from dataclasses import replace
            desk = replace(desk, origin=f"http://127.0.0.1:{sock.getsockname()[1]}")
        app = create_app(learning=access, drafts=drafts, campaign=campaign, desk=desk)
        # This small HTTP-only test loop needs no subprocess support. On Windows 3.12
        # a reset during Proactor shutdown can leave the server waiting for a detach.
        loop = "asyncio:SelectorEventLoop" if sys.platform == "win32" else "auto"
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="error", loop=loop))
        thread = Thread(target=server.run, kwargs={"sockets":[sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic()+10
            while not server.started:
                assert thread.is_alive() and time.monotonic()<deadline
                time.sleep(0.02)
            with httpx.Client(base_url=f"http://127.0.0.1:{sock.getsockname()[1]}",
                              trust_env=False, timeout=5) as client:
                yield client
        finally:
            server.should_exit = True
            thread.join(timeout=6)
            assert not thread.is_alive()


def test_loopback_close_after_reset(monkeypatch):
    """A Windows peer reset on final shutdown must not strand the lab server thread."""
    original = socket.socket.shutdown
    with serve() as client:
        address = ("127.0.0.1", client.base_url.port)

        def interrupted(sock, how):
            if how == socket.SHUT_RDWR and sock.fileno() >= 0 and sock.getsockname() == address:
                raise ConnectionResetError(10054, "synthetic peer close")
            return original(sock, how)

        monkeypatch.setattr(socket.socket, "shutdown", interrupted)
        endpoint = "/api/v1/health/live"
        assert client.get(endpoint, headers={"Connection": "close"}).status_code == 200
        assert client.get(endpoint).status_code == 200


PATH = "/api/v1/learning/K024/skills/KP-032?window=30d"


@pytest.fixture(scope="module")
def reader(reporting, roles):
    with reporting.begin() as conn:
        conn.execute(text("""
            GRANT SELECT ON public.platform858_revision,p032_v1.report_series,
                p032_v1.report_snapshot,p032_v1.version_ref TO lab_view
        """))
        conn.execute(text("""
            GRANT SELECT (snapshot_id,series_id,learner_id,class_id,skill,result)
            ON p032_v1.learning_batch TO lab_view
        """))
    return roles["lab_view"]


def test_reader_does_not_get_raw_exports(reader):
    for stmt in ["SELECT source_rows FROM p032_v1.learning_batch",
                 "UPDATE p032_v1.learning_batch SET result=NULL"]:
        with pytest.raises(ProgrammingError) as exc, reader.begin() as conn:
            conn.execute(text(stmt))
        assert exc.value.orig.sqlstate == "42501"


def test_k024_http(reporting, setup, reader):
    access, d = setup
    with serve(replace(access, engine=reader)) as client:
        def get(who, suffix=""):
            return client.get(PATH+suffix, headers={"Cookie":f"{COOKIE}={d[who]}"})
        assert client.get("/api/v1/health/ready").status_code == 200
        assert client.get(PATH).status_code == 401
        assert get("operator", "&role=teacher").status_code == 404
        assert get("teacher").json() == {"status": "pending"}
        snap, _ = send(access)
        student = get("student").json()
        assert get("teacher").json() == student
        assert student["snapshot"] == str(snap)
        assert (student["correct"], student["eligible"], student["rate"]) == (15,24,0.625)
        assert "source_rows" not in student and student["mastery"] is None
        rows = [attempt(i, person=d["person"]) for i in range(24)]
        rows[0]["marks"].append(dict(rev=2, signed=END.isoformat(), recorded=END.isoformat(),
                                     correct=False, error="plot"))
        send(access, rows, rev=1)
        assert get("teacher").json()["correct"] == 14
        assert get("student", "&revision=1").json() == student
        send(access, [], rev=2)
        assert get("student").json()["rate"] is None
        with reporting.begin() as conn:
            conn.execute(text("""
                INSERT INTO p032_v1.identity_decision
                VALUES (:member,2,1,false,now(),NULL,:person,:permission,now())
            """), d)
            conn.execute(text("UPDATE p032_v1.identity_scope SET current_rev=2 WHERE id=:member"), d)
        assert get("student", "&revision=1").status_code == 404
        assert get("teacher", "&revision=1").status_code == 404
    print("K024 equality 15/24, corrected 14/24, empty null, prior access revoked")


def test_both_browsers(setup, reader):
    access, d = setup
    send(access)
    rows = [attempt(i, person=d["person"]) for i in range(24)]
    rows[0]["marks"].append(dict(rev=2, signed=END.isoformat(), recorded=END.isoformat(),
                                 correct=False, error="plot"))
    send(access, rows, rev=1)
    with serve(replace(access, engine=reader)) as client:
        subprocess.run(
            ["node", "tests/learning-lab.mjs"], cwd=ROOT.parent/"web",
            env={**os.environ, "LAB_ORIGIN":str(client.base_url).rstrip("/"),
                 "LAB_STUDENT":d["student"], "LAB_TEACHER":d["teacher"], "LAB_OPERATOR":d["operator"]},
            timeout=50, check=True,
        )


def test_dump_restore(reporting, setup, reader):
    access, d = setup
    send(access)
    send(access, [], rev=1, size=24)
    db = reporting.url.database
    assert re.fullmatch("lab858_[0-9a-f]{16}", db)
    cid = docker("ps", "--no-trunc", "-q", "--filter", "label=com.docker.compose.project="+db)
    assert re.fullmatch("[a-f0-9]{64}", cid)
    restored = "recovery_" + secrets.token_hex(8)
    def run(*command, data=None):
        return subprocess.run(["docker","exec","-i","-u","postgres",cid,*command],
                              input=data, capture_output=True, timeout=35, check=True).stdout
    backup = run("pg_dump","-Fc","--no-owner","-d",db)
    assert backup.startswith(b"PGDMP")
    run("createdb",restored)
    restore = ("pg_restore","--exit-on-error","--single-transaction","--no-owner","-d",restored)
    with pytest.raises(subprocess.CalledProcessError):
        run(*restore, data=backup[:len(backup)//2])
    target = create_engine(reporting.url.set(database=restored), hide_parameters=True)
    recovered_reader = create_engine(reader.url.set(database=restored), hide_parameters=True)
    try:
        with target.begin() as conn:
            assert conn.scalar(text("SELECT to_regnamespace('p032_v1')")) is None
        run(*restore, data=backup)
        with target.begin() as conn:
            conn.execute(text("UPDATE p032_v1.web_session SET revoked_at=now() WHERE revoked_at IS NULL"))
            conn.execute(text("UPDATE p032_v1.account SET session_epoch=session_epoch+1"))
            assert conn.scalar(text("SELECT current_database()")) == restored
            assert conn.scalar(text("""
                SELECT count(*) FROM p032_v1.learning_batch WHERE series_id=:series AND reason='row_count'
            """), d) == 1
            recovered = report(conn, access.series)
            rows = conn.scalar(text("""
                SELECT source_rows FROM p032_v1.learning_batch
                WHERE series_id=:series AND snapshot_id IS NOT NULL
            """), d)
            replay = calculate(rows, d["person"], access.series.skill, END, END)
            assert all(recovered[k] == v for k, v in replay.items())
        with reporting.begin() as conn:
            assert recovered == report(conn, access.series)
        with serve(replace(access,engine=recovered_reader)) as client:
            assert client.get("/api/v1/health/ready").status_code == 200
            assert client.get(PATH, headers={"Cookie":f"{COOKIE}={d['student']}"}).status_code == 401
    finally:
        recovered_reader.dispose()
        target.dispose()
    print("truncated archive refused; restore matched source, snapshot and quarantine; old cookie denied")
