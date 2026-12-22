"""P05. Trusted internal material gates, disposable PostgreSQL and optional Redis."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from queue import Queue
from threading import Event
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.materials import Scope, candidates, current, decide, DecisionConflict, input_sources
from app.registration import Edition, ImportConflict, Page, register
from postgres_lab import database, docker, migrated, plan, sample, wait_for_blocker
from redis_lab import server
from segment_cache import SegmentCache


@pytest.fixture(scope="module")
def materials(migrated):
    with migrated.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        db = conn.connection.driver_connection
        db.execute(plan(command.upgrade, "0001:0002"))
        assert db.execute("SELECT count(*) FROM pg_tables WHERE schemaname='p032_v1'").fetchone() == (27,)
        assert db.execute("""
            SELECT count(*), bool_and(convalidated) FROM pg_constraint
            WHERE connamespace='p032_v1'::regnamespace AND contype='f'
        """).fetchone() == (50, True)
    return migrated


@pytest.fixture
def file(materials, sample):
    return seed_file(materials, sample)


def seed_file(materials, sample):
    _, data, _ = sample
    data.update({k: uuid4() for k in (
        "parser region body old_body source_proof asset reg version old_reg old_version "
        "why marketing why_old archive why_teach teaching scan audience page old_page chunk old_chunk"
    ).split()})
    script = Path(__file__).with_name("material_fixtures.sql").read_text(encoding="utf-8")
    with materials.begin() as conn:
        for sql in script.split(";"):
            if sql.strip():
                conn.execute(text(sql), data)
    return Scope(data["org"], data["version"], "admissions", data["audience"]), data


def change(conn, wanted, d, expected=0, allow=True, **kwargs):
    return decide(conn, wanted, expected=expected, allow=allow, person=d["person"],
                  reason=d["why"], scan=None if allow else d["scan"], **kwargs)


def test_retain_versions_across_rollback(materials, file):
    wanted, d = file
    with materials.begin() as conn:
        change(conn, wanted, d)
    with materials.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        db = conn.connection.driver_connection
        marker = "SELECT tableoid, id, current_rev FROM p032_v1.permit_scope ORDER BY id"
        original = db.execute(marker).fetchall()
        db.execute(plan(command.downgrade, "0002:0001"))
        assert db.execute("SELECT to_regclass('p032_v1.permit_scope')").fetchone() == (None,)
        assert db.execute(marker.replace("p032_v1.", "p05_held.")).fetchall() == original
        with pytest.raises(psycopg.errors.RaiseException, match="held material"):
            db.execute(plan(command.upgrade, "0001:0002"))
        db.execute("ROLLBACK")
        db.execute(plan(command.upgrade, "0001:0002", "restore=held"))
        assert db.execute(marker).fetchall() == original
    with materials.begin() as conn:
        assert current(conn, wanted).rev == 1
    print("27 tables, 50 FK; 0002 -> 0001 -> 0002, same permission history")


def test_version_and_purpose(materials, file):
    wanted, d = file
    teach = replace(wanted, purpose="teaching")
    archive = replace(teach, version=d["old_version"])
    with materials.begin() as conn:
        assert current(conn, wanted) is None
        for target, proof in [(teach, "why_teach"), (archive, "why_old")]:
            change(conn, target, dict(d, why=d[proof]))
        assert current(conn, wanted) is None
        assert current(conn, replace(teach, audience=uuid4())) is None
        assert current(conn, replace(teach, org=uuid4())) is None
    old = candidates(materials, archive, d["parser"])
    new = candidates(materials, teach, d["parser"])
    with materials.begin() as conn:
        assert input_sources(conn, archive, d["parser"], old)[0].page == 3
        assert input_sources(conn, teach, d["parser"], new)[0].page == 5
        assert input_sources(conn, teach, d["parser"], old) == ()
        assert input_sources(conn, wanted, d["parser"], new) == ()
        assert input_sources(conn, teach, uuid4(), new) == ()
        assert input_sources(conn, teach, d["parser"], replace(new, chunks=old.chunks)) == ()


def test_scope_invariants(materials, file):
    wanted, d = file
    with pytest.raises(IntegrityError) as err, materials.begin() as conn:
        conn.execute(text("""
            INSERT INTO p032_v1.permit_scope VALUES
            (gen_random_uuid(),:version,'admissions',:audience,NULL)
        """), d)
    assert err.value.orig.sqlstate == "23505"
    with pytest.raises(IntegrityError) as err, materials.begin() as conn:
        conn.execute(text("""
            INSERT INTO p032_v1.chunk VALUES
            (gen_random_uuid(),:old_version,:page,:parser,2,:body)
        """), d)
    assert err.value.orig.sqlstate == "23503"
    with pytest.raises(DecisionConflict), materials.begin() as conn:
        change(conn, wanted, dict(d, why=d["why_teach"]))
    with materials.begin() as conn:
        change(conn, wanted, d)
    with materials.begin() as conn:
        with pytest.raises(DecisionConflict):
            change(conn, wanted, dict(d, scan=d["why"]), 1, False)
        with pytest.raises(DecisionConflict):
            change(conn, wanted, d, 0, False)
    with materials.begin() as conn:
        assert current(conn, wanted).rev == 1
        assert conn.scalar(text("""
            SELECT count(*) FROM p032_v1.permit_decision WHERE scope_id=:marketing
        """), d) == 1


def test_expiry(materials, file):
    wanted, d = file
    with materials.begin() as conn:
        until = conn.scalar(text("SELECT clock_timestamp() + interval '400 ms'"))
        change(conn, wanted, d, until=until)
        assert current(conn, wanted)
        conn.execute(text("SELECT pg_sleep_until(:until)"), {"until": until})
        assert current(conn, wanted) is None


@pytest.mark.parametrize("write_first", [True, False])
def test_competing_checks(materials, file, write_first):
    wanted, d = file
    with materials.begin() as conn:
        change(conn, wanted, d)
    picked = candidates(materials, wanted, d["parser"])
    started = Queue()

    def contender():
        with materials.begin() as conn:
            started.put(conn.scalar(text("SELECT pg_backend_pid()")))
            if write_first:
                return input_sources(conn, wanted, d["parser"], picked)
            return change(conn, wanted, d, 1, False)

    with ThreadPoolExecutor(max_workers=1) as pool:
        with materials.begin() as holder:
            if write_first:
                change(holder, wanted, d, 1, False)
            else:
                assert input_sources(holder, wanted, d["parser"], picked)
            pending = pool.submit(contender)
            wait_for_blocker(holder, started)
        result = pending.result(timeout=5)
    if write_first:
        assert result == ()
    else:
        assert result.rev == 2
    assert candidates(materials, wanted, d["parser"]) is None
    print("blocking confirmed; first:", "suspension" if write_first else "input preparation")


def test_late_cache_fill(materials, file, server):
    wanted, d = file
    teach = replace(wanted, purpose="teaching")
    client, _ = server
    cache = SegmentCache(client)
    with materials.begin() as conn:
        change(conn, wanted, d)
        change(conn, teach, dict(d, why=d["why_teach"]))
    parser = d["parser"]
    before = candidates(materials, wanted, parser, cache)
    assert candidates(materials, wanted, parser, cache) == before
    key, = client.keys("858:*")
    value = client.get(key)
    assert value == str(d["chunk"])
    teaching = candidates(materials, teach, parser, cache)
    with materials.begin() as conn:
        change(conn, wanted, d, 1, False)
    client.delete(key)
    client.set(key, value, ex=60)  # A delayed fill from revision 1 after the purge.
    assert client.pttl(key) > 0
    assert candidates(materials, wanted, parser, cache) is None
    assert candidates(materials, teach, parser, cache) == teaching
    with materials.begin() as conn:
        assert input_sources(conn, wanted, parser, before) == ()
        assert input_sources(conn, teach, parser, teaching)[0].content == d["body"]
        assert conn.scalar(text("SELECT count(*) FROM p032_v1.suspension WHERE scope_id=:marketing"), d) == 1
        change(conn, wanted, d, 2, True)
    fresh = candidates(materials, wanted, parser, cache)
    assert fresh.permit.rev == 3
    assert cache.events == {"hit": 2, "miss": 3, "fill": 3}
    with materials.begin() as conn:
        assert input_sources(conn, wanted, parser, before) == ()
        assert input_sources(conn, wanted, parser, fresh)
    print("late refill: admissions denied, teaching allowed, regrant rev3", cache.events)


def test_revocation_during_fill(materials, file, server):
    wanted, d = file
    client, _ = server
    ready, resume = Event(), Event()

    class DelayedCache(SegmentCache):
        def write(self, key, chunks):
            ready.set()
            assert resume.wait(8)
            super().write(key, chunks)

    with materials.begin() as conn:
        change(conn, wanted, d)
    cache = DelayedCache(client)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(candidates, materials, wanted, d["parser"], cache)
        try:
            assert ready.wait(5)
            with materials.begin() as conn:
                change(conn, wanted, d, 1, False)
        finally:
            resume.set()
        obsolete = future.result(timeout=5)
    key, = client.keys("858:*")
    assert client.pttl(key) > 0 and obsolete.permit.rev == 1
    with materials.begin() as conn:
        assert input_sources(conn, wanted, d["parser"], obsolete) == ()
    assert candidates(materials, wanted, d["parser"], cache) is None
    print("suspension committed before delayed Redis SET: stale candidate blocked")


def test_cache_failure(materials, file, server):
    wanted, d = file
    client, cid = server
    cache = SegmentCache(client)
    with materials.begin() as conn:
        change(conn, wanted, d)
    first = candidates(materials, wanted, d["parser"], cache)
    key, = client.keys("858:*")
    client.set(key, str(d["old_chunk"]))
    forged = candidates(materials, wanted, d["parser"], cache)
    with materials.begin() as conn:
        assert input_sources(conn, wanted, d["parser"], forged) == ()
    client.set(key, "corrupt")
    assert candidates(materials, wanted, d["parser"], cache) == first
    docker("stop", "--time", "3", cid)
    assert candidates(materials, wanted, d["parser"], cache) == first
    assert cache.events["read_failure"] == 2 and cache.events["write_failure"] == 1
    with materials.begin() as conn:
        change(conn, wanted, d, 1, False)
    assert candidates(materials, wanted, d["parser"], cache) is None
    print("invalid or stopped cache, PG authority retained", cache.events)



@pytest.fixture
def edition(materials, file):
    wanted, d = file
    v = Edition(d["org"], d["asset"], uuid4(), 3, uuid4(), "sim-v3", 12,
                uuid4(), d["parser"], (Page(6, d["region"], d["body"]),))
    with materials.begin() as conn:
        conn.execute(text("""
            INSERT INTO p032_v1.evidence
            (id,org_id,environment_ref,issuer,kind,object_ref,digest,recorded_at)
            VALUES (:proof,:org,:env,'lab','registration',:version,'sim-v3',now())
        """), dict(proof=v.proof, org=v.org, env=d["env"], version=v.version))
        change(conn, wanted, d)
    return v


def test_import_failure_and_replay(materials, file, edition):
    wanted, d = file
    page, = edition.pages
    with materials.begin() as conn:
        for bad in [replace(page, page=13), replace(page, content=uuid4())]:
            with pytest.raises(ImportConflict):
                register(conn, replace(edition, pages=(page, bad)))
            for table, key in [("asset_version", "id"), ("location", "asset_version_id"),
                               ("chunk", "asset_version_id")]:
                assert not conn.scalar(text(f"SELECT count(*) FROM p032_v1.{table} WHERE {key}=:v"),
                                       {"v": edition.version})
        assert current(conn, wanted).rev == 1
        assert register(conn, edition)
        assert not register(conn, edition)
        with pytest.raises(ImportConflict):
            register(conn, replace(edition, pages=(replace(page, page=5),)))
        with pytest.raises(ImportConflict):
            register(conn, replace(edition, digest="changed"))
        assert current(conn, replace(wanted, version=edition.version)) is None
    print("failed second page rolled back; older version readable, replay and new-version deny verified")


def test_concurrent_registration(materials, edition):
    started = Queue()

    def retry():
        with materials.begin() as conn:
            started.put(conn.scalar(text("SELECT pg_backend_pid()")))
            return register(conn, edition)

    with ThreadPoolExecutor(max_workers=1) as pool:
        with materials.begin() as holder:
            assert register(holder, edition)
            pending = pool.submit(retry)
            wait_for_blocker(holder, started)
        assert pending.result(timeout=5) is False
    with materials.begin() as conn:
        assert conn.scalar(text("SELECT count(*) FROM p032_v1.chunk WHERE asset_version_id=:v"),
                           {"v": edition.version}) == 1
    print("contending registration: one insert, one replay")
