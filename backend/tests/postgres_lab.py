"""Opt-in PostgreSQL rehearsal. This file is excluded from normal test discovery."""

import io
import json
import os
import re
import secrets
import subprocess
import time
from argparse import Namespace
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from queue import Queue
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import URL, create_engine, text
from sqlalchemy.exc import IntegrityError, ProgrammingError

from app.claims import AcceptedTask, GrantBasis, claim, finish

IMAGE = "postgres:17.11-alpine"
ROOT = Path(__file__).resolve().parents[1]


def docker(*args, env=None):
    return subprocess.run(
        ["docker", *args], env=env, capture_output=True, check=True,
        text=True, timeout=40,
    ).stdout.strip()


@pytest.fixture(scope="module")
def database():
    if os.getenv("APP858_ENV") != "test" or os.getenv("APP858_LAB") != "disposable":
        pytest.fail("requires APP858_ENV=test and APP858_LAB=disposable")
    if os.getenv("DATABASE_URL") or any(key.startswith("PG") for key in os.environ):
        pytest.fail("remove external database settings before running the lab")
    if docker("context", "show") != "desktop-linux" or os.getenv("DOCKER_HOST"):
        pytest.fail("requires local Docker Desktop")
    endpoint = docker("context", "inspect", "desktop-linux", "--format", "{{.Endpoints.docker.Host}}")
    if endpoint != "npipe:////./pipe/dockerDesktopLinuxEngine":
        pytest.fail("unexpected Docker endpoint")

    name = "lab858_" + secrets.token_hex(8)
    password = secrets.token_urlsafe(32)
    cid = docker(
        "create", "--pull=never", "--name", name, "--publish", "127.0.0.1::5432",
        "--tmpfs", "/var/lib/postgresql/data:rw,size=256m",
        "--env", "POSTGRES_DB=" + name, "--env", "POSTGRES_PASSWORD", IMAGE,
        env={**os.environ, "POSTGRES_PASSWORD": password},
    )
    if not re.fullmatch("[a-f0-9]{64}", cid):
        pytest.fail("Docker did not return a container id")
    try:
        docker("start", cid)
        mounts = json.loads(docker("inspect", "--format", "{{json .Mounts}}", cid))
        assert all(m["Type"] == "tmpfs" for m in mounts)
        address = docker("port", cid, "5432/tcp")
        assert re.fullmatch(r"127\.0\.0\.1:\d+", address)
        url = URL.create("postgresql+psycopg", username="postgres", password=password,
                         host="127.0.0.1", port=int(address.split(":")[1]), database=name)
        engine = create_engine(url, connect_args={"connect_timeout": 3}, hide_parameters=True)
        try:
            deadline = time.monotonic() + 35
            while True:
                try:
                    with engine.connect() as conn:
                        assert conn.scalar(text("SELECT current_database()")) == name
                        assert conn.get_isolation_level() == "READ COMMITTED"
                        print("PostgreSQL", conn.dialect.server_version_info, "READ COMMITTED")
                    break
                except Exception as exc:
                    if time.monotonic() > deadline or isinstance(exc, AssertionError):
                        raise
                    time.sleep(0.3)
            yield engine
        finally:
            engine.dispose()
    finally:
        docker("rm", "--force", "--volumes", cid)
        assert not docker("ps", "-a", "--filter", "id=" + cid, "--quiet")
        print("Removed disposable container", name)


def plan(direction, revisions, *options):
    output = io.StringIO()
    config = Config(ROOT / "alembic.ini", output_buffer=output, cmd_opts=Namespace(x=list(options)))
    direction(config, revisions, sql=True)
    return output.getvalue()


@pytest.fixture(scope="module")
def migrated(database):
    up = plan(command.upgrade, "head")
    down = plan(command.downgrade, "0001:0000")
    restore = plan(command.upgrade, "0000:0001", "restore=held")
    with database.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        db = conn.connection.driver_connection
        with pytest.raises(psycopg.errors.DivisionByZero):
            db.execute(up.replace("COMMIT;", "SELECT 1/0; COMMIT;"))
        db.execute("ROLLBACK")
        assert db.execute("SELECT to_regnamespace('p032_v1'), to_regclass('public.platform858_revision')").fetchone() == (None, None)
        db.execute(up)

        revision = "SELECT version_num FROM public.platform858_revision"
        assert db.execute(revision).fetchall() == [("0001",)]
        assert db.execute("""
            SELECT count(*) FROM pg_tables WHERE schemaname = 'p032_v1'
        """).fetchone() == (19,)
        assert db.execute("""
            SELECT count(*), bool_and(convalidated) FROM pg_constraint
            WHERE connamespace='p032_v1'::regnamespace AND contype='f'
        """).fetchone() == (33, True)
        db.execute("INSERT INTO p032_v1.person VALUES (gen_random_uuid(), gen_random_uuid(), gen_random_uuid())")
        marker = "SELECT tableoid, id FROM p032_v1.person"
        original = db.execute(marker).fetchall()
        assert len(original) == 1
        db.execute(down)
        assert db.execute(revision).fetchall() == [("0000",)]
        assert db.execute("SELECT to_regnamespace('p032_v1')").fetchone() == (None,)
        assert db.execute(marker.replace("p032_v1.", "p032_v1_held.")).fetchall() == original
        with pytest.raises(psycopg.errors.RaiseException, match="held schema exists"):
            db.execute(plan(command.upgrade, "0000:0001"))
        db.execute("ROLLBACK")
        db.execute(restore)
        assert db.execute(marker).fetchall() == original
        assert db.execute(revision).fetchall() == [("0001",)]
        with pytest.raises(psycopg.errors.RaiseException, match="unexpected migration revision"):
            db.execute(restore)
        db.execute("ROLLBACK")
        print("22012 rolled back; 19 tables, 33 foreign keys; 0001 -> 0000 -> 0001; same table and row")
    return database


def test_migration_round_trip(migrated):
    with migrated.connect() as conn:
        assert conn.scalar(text("SELECT version_num FROM public.platform858_revision")) == "0001"


@pytest.fixture
def sample(migrated):
    names = ("env inventory ceiling org source person account session issued_ref permission "
             "proof receipt grant recovery task account_scope role member role_key group_key "
             "operation audit input_id step")
    data = {key: uuid4() for key in names.split()}
    data["digest"] = str(uuid4())
    fixture = Path(__file__).with_name("claim_fixtures.sql").read_text(encoding="utf-8")
    with migrated.begin() as conn:
        for sql in fixture.split(";"):
            if sql.strip():
                conn.execute(text(sql), data)
    basis = frozenset({
        GrantBasis(data["account_scope"], "account", 1),
        GrantBasis(data["role"], "role", 1),
        GrantBasis(data["member"], "member", 1),
    })
    task = AcceptedTask(
        data["task"], data["step"], data["grant"], data["input_id"], data["account"],
        data["person"], data["org"], data["issued_ref"], basis,
    )
    return task, data


@pytest.mark.parametrize("commit_first", [True, False], ids=["commit", "rollback"])
def test_contending_workers(migrated, sample, commit_first):
    task, data = sample
    recovery, a7, a8 = data["recovery"], uuid4(), uuid4()
    started = Queue()

    def competing_claim():
        with migrated.begin() as other:
            other.execute(text("SET LOCAL lock_timeout = '12s'"))
            started.put(other.scalar(text("SELECT pg_backend_pid()")))
            return claim(other, task, recovery, a8, revision=1)

    with ThreadPoolExecutor(max_workers=1) as pool:
        with migrated.connect() as first:
            tx = first.begin()
            assert claim(first, task, recovery, a7, revision=1)
            second = pool.submit(competing_claim)
            pid = started.get(timeout=5)
            deadline = time.monotonic() + 5
            while not first.scalar(text("SELECT pg_backend_pid() = ANY(pg_blocking_pids(:pid))"),
                                   {"pid": pid}):
                assert time.monotonic() < deadline, "worker B never waited for worker A"
                time.sleep(0.02)
            if commit_first:
                tx.commit()
            else:
                tx.rollback()
        assert second.result(timeout=6) is not commit_first
    winner = a7 if commit_first else a8
    with migrated.connect() as conn:
        assert conn.scalars(text("SELECT id FROM p032_v1.attempt WHERE step_id=:step AND can_write"),
                            data).all() == [winner]
        assert conn.scalar(text("SELECT revision FROM p032_v1.task WHERE id=:task"), data) == 2
    print("blocking confirmed, winner:", "A7" if commit_first else "A8")


def test_unique_writer_and_late_completion(migrated, sample):
    task, data = sample
    recovery, a7, a8 = data["recovery"], uuid4(), uuid4()
    with migrated.begin() as conn:
        assert claim(conn, task, recovery, a7, 1)
    insert = text("INSERT INTO p032_v1.attempt VALUES (:attempt, :step, :recovery, 2, true)")
    with pytest.raises(IntegrityError) as error, migrated.begin() as conn:
        conn.execute(insert, dict(data, attempt=a8))
    assert error.value.orig.sqlstate == "23505"
    assert error.value.orig.diag.constraint_name == "ux_attempt_writer"

    with migrated.begin() as conn:
        # Simulate the state after a verified takeover in a no-side-effect task.
        conn.execute(text("UPDATE p032_v1.attempt SET can_write=false WHERE id=:a"), {"a": a7})
        conn.execute(insert, dict(data, attempt=a8))
        other_batch = uuid4()
        conn.execute(text("INSERT INTO p032_v1.recovery_batch VALUES (:other, :env, :proof, now())"),
                     dict(data, other=other_batch))
    with migrated.begin() as conn:
        assert not finish(conn, task, recovery, a7, 2)
        assert not finish(conn, task, other_batch, a8, 2)
        assert not finish(conn, task, recovery, a8, 1)
        assert finish(conn, task, recovery, a8, 2)
        assert not finish(conn, task, recovery, a8, 2)
        assert conn.scalar(text("SELECT revision FROM p032_v1.task WHERE id=:task"), data) == 3
    print("23505 ux_attempt_writer; late, wrong batch, stale, current, duplicate = 0 0 0 1 0")


@pytest.mark.parametrize("change", ["logout", "regrant", "missing", "revoked", "expired"])
def test_authorization_at_completion(migrated, sample, change):
    task, data = sample
    attempt = uuid4()
    with migrated.begin() as conn:
        assert claim(conn, task, data["recovery"], attempt, 1)
    with migrated.begin() as conn:
        if change == "logout":
            conn.execute(text("UPDATE p032_v1.web_session SET revoked_at=now() WHERE id=:session"), data)
        elif change == "regrant":
            for rev in [2, 3]:
                conn.execute(text("""
                    INSERT INTO p032_v1.identity_decision VALUES
                    (:role, :rev, :prev, :allowed, now(), NULL, :person, :permission, now())
                """), dict(data, rev=rev, prev=rev-1, allowed=rev == 3))
                conn.execute(text("UPDATE p032_v1.identity_scope SET current_rev=:rev WHERE id=:role"),
                             dict(data, rev=rev))
        elif change == "missing":
            # Fault injection on this test's synthetic record only.
            conn.execute(text("DELETE FROM p032_v1.grant_identity WHERE grant_id=:grant AND scope_id=:role"), data)
        elif change == "revoked":
            conn.execute(text("SELECT id FROM p032_v1.task_grant WHERE id=:grant FOR UPDATE"), data)
            conn.execute(text("INSERT INTO p032_v1.grant_revocation VALUES (:grant,:permission,now())"), data)
        else:
            conn.execute(text("""
                UPDATE p032_v1.identity_decision
                SET valid_from=now()-interval '2 hours', valid_until=now()-interval '1 hour'
                WHERE scope_id=:member AND rev=1
            """), data)
    with migrated.begin() as conn:
        assert finish(conn, task, data["recovery"], attempt, 2) == (change == "logout")
        print(change, "write allowed:", change == "logout")


def test_wrong_scope_and_read_only_role(migrated, sample):
    task, data = sample
    with migrated.begin() as conn:
        assert not claim(conn, replace(task, org=uuid4()), data["recovery"], uuid4(), 1)
        conn.execute(text("CREATE ROLE lab_reader NOLOGIN"))
        conn.execute(text("GRANT USAGE ON SCHEMA p032_v1 TO lab_reader"))
        conn.execute(text("GRANT SELECT ON p032_v1.task TO lab_reader"))
    with pytest.raises(ProgrammingError) as error, migrated.begin() as conn:
        conn.execute(text("SET LOCAL ROLE lab_reader"))
        assert conn.scalar(text("SELECT status FROM p032_v1.task WHERE id=:task"), data) == "queued"
        conn.execute(text("UPDATE p032_v1.task SET status='running' WHERE id=:task"), data)
    assert error.value.orig.sqlstate == "42501"
    print("reader write denied 42501")
