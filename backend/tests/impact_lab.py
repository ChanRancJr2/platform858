"""Integrated rollback, adoption, multi-source withdrawal and loopback release smoke tests."""
import secrets
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Thread
from uuid import uuid4

import httpx
import psycopg
import pytest
import uvicorn
from alembic import command
from sqlalchemy import create_engine, text

from app.impact import (Adoption, InvalidRecord, affected, record_receipt,
                        request_withdrawal, seal_draft)
from app.impact_api import ImpactAccess
from app.main import create_app
from app.materials import decide
from compose_database import database
from material_lab import file, materials
from postgres_lab import migrated, plan, sample


@pytest.fixture(scope="module")
def deployed(materials):
    with materials.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        db = conn.connection.driver_connection
        db.execute(plan(command.upgrade, "0002:0003"))
        assert db.execute("SELECT count(*) FROM pg_tables WHERE schemaname='p032_v1'").fetchone() == (50,)
        assert db.execute("""
            SELECT count(*), bool_and(convalidated) FROM pg_constraint
            WHERE connamespace='p032_v1'::regnamespace AND contype='f'
        """).fetchone() == (122, True)
    return materials


def proof(conn, d, kind, subject):
    return conn.scalar(text("""
        INSERT INTO p032_v1.evidence
            (id,org_id,environment_ref,issuer,kind,object_ref,digest,recorded_at)
        VALUES (gen_random_uuid(),:org,:env,'lab',:kind,:subject,'synthetic',now())
        RETURNING id
    """), dict(d, kind=kind, subject=subject))


def draft(conn, d, n, items):
    target, draft_id = uuid4(), uuid4()
    conn.execute(text("""
        INSERT INTO p032_v1.draft_version VALUES (:draft,:work,:rev,:person,:body,:permission)
    """), dict(d, draft=draft_id, rev=n))
    seal_draft(conn, org=d["org"], purpose="admissions", audience=d["audience"],
               draft=draft_id, target=target, manifest=proof(conn, d, "use_manifest", target),
               checked=proof(conn, d, "use_check", target), expected_count=2, uses=tuple(items))
    return draft_id, target


def submit(conn, d, items):
    for stmt in [
        "INSERT INTO trial_check VALUES (:trial,:body,'text','desktop',:body,true,:proof)",
        "INSERT INTO edition VALUES (:edition,:work,'web',:draft,NULL,:body,:proof,:trial)",
        "INSERT INTO edition_maker VALUES (:edition,:person)",
        "INSERT INTO submission VALUES (:submission,:edition,'web',:proof,2,now())",
        "INSERT INTO person VALUES (:reviewer,:org,gen_random_uuid())",
        "INSERT INTO approval VALUES (:approval,:submission,1,:reviewer,true,:proof)",
        """INSERT INTO domain_event VALUES ('01',:event,'Signed',1,'submission',:submission,
           1,1,now(),now(),now(),:proof,:event,:event,:body)""",
        "INSERT INTO duty VALUES (:duty,'01',:event,'01','delivery','sim',:body)",
        """INSERT INTO delivery (id,submission_id,edition_id,channel,approval_id,signed,snapshot_ref,duty_id)
           VALUES (:delivery,:submission,:edition,'web',:approval,true,:snapshot,:duty)"""
    ]:
        conn.execute(text(stmt), d)
    for i, item in enumerate(items, 1):
        conn.execute(text("INSERT INTO submission_item VALUES (:submission,:i,:target,:u)"),
                     dict(d, i=i, u=item.id))


@pytest.fixture
def published(deployed, file):
    wanted, d = file
    d.update({key: uuid4() for key in (
        "work second event duty trial edition submission reviewer approval delivery"
    ).split()})
    scopes = [wanted, replace(wanted, version=d["old_version"])]
    with deployed.begin() as conn:
        conn.execute(text("SET LOCAL search_path=p032_v1,pg_catalog,pg_temp"))
        conn.execute(text("INSERT INTO work VALUES (:work,:body,:body,'web',1,1)"), d)
        conn.execute(text("""
            INSERT INTO permit_scope VALUES (:second,:old_version,'admissions',:audience,NULL)
        """), d)
        items = []
        for n, (scope, key, loc) in enumerate(zip(scopes, ["marketing","second"], ["page","old_page"]), 1):
            permit = decide(conn, scope, expected=0, allow=True, person=d["person"],
                            reason=proof(conn, d, "permit_reason", d[key]))
            uid = uuid4()
            items.append(Adoption(uid, "caption", n, scope, permit, d[loc],
                                  proof(conn, d, "actual_use", uid)))
        _, d["initial"] = draft(conn, d, 1, items)
        children = []
        for item in items:
            uid = uuid4()
            children.append(replace(item, id=uid, parent=item.id,
                                    proof=proof(conn, d, "actual_use", uid),
                                    mapping=proof(conn, d, "use_mapping", uid)))
        d["draft"], d["target"] = draft(conn, d, 2, children)
        d["snapshot"] = proof(conn, d, "delivery_snapshot", d["delivery"])
        submit(conn, d, children)
        d["items"] = items
        d["stops"] = []
        for item in items:
            sid = item.permit.scope
            decide(conn, item.scope, expected=1, allow=False, person=d["person"],
                   reason=proof(conn, d, "permit_reason", sid),
                   scan=proof(conn, d, "suspension_scan", sid))
            d["stops"].append(conn.scalar(text("SELECT id FROM suspension WHERE scope_id=:s"), {"s": sid}))
        d["request"] = proof(conn, d, "withdraw_request", d["delivery"])
        d["ack"] = proof(conn, d, "withdraw_receipt", d["delivery"])
    return d


def test_impact_restore(deployed, published):
    d = published
    with deployed.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        db = conn.connection.driver_connection
        marker = "SELECT tableoid,id FROM p032_v1.actual_use ORDER BY id"
        original = db.execute(marker).fetchall()
        assert len(original) == 4
        db.execute(plan(command.downgrade, "0003:0002"))
        assert not ImpactAccess(deployed, d["org"], "unused").ready()
        assert db.execute(marker.replace("p032_v1.", "p05_impact_held.")).fetchall() == original
        with pytest.raises(psycopg.errors.RaiseException, match="held impact"):
            db.execute(plan(command.upgrade, "0002:0003"))
        db.execute("ROLLBACK")
        db.execute(plan(command.upgrade, "0002:0003", "restore=held"))
        assert db.execute(marker).fetchall() == original
    print("50 tables, 122 FK, impact rollback and restoration preserved 4 uses")


def test_converging_withdrawals(deployed, published):
    d = published
    org, delivery = d["org"], d["delivery"]

    def send(stop):
        with deployed.begin() as conn:
            return request_withdrawal(conn, org, stop, delivery, d["request"])

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(send, d["stops"])) == [False, True]
    with deployed.begin() as conn:
        for stop in d["stops"]:
            impact = affected(conn, org, stop)
            assert set(impact["targets"]) == {d["initial"], d["target"]}
            assert len(impact["uses"]) == 2
            assert impact["deliveries"] == {delivery: "requested"}
        with pytest.raises(InvalidRecord):
            record_receipt(conn, org, delivery, d["request"])
        for _ in range(2):
            record_receipt(conn, org, delivery, d["ack"])
        with pytest.raises(InvalidRecord):
            record_receipt(conn, org, delivery, proof(conn, d, "withdraw_receipt", delivery))
        assert affected(conn, org, stop)["deliveries"] == {delivery: "withdrawn"}
    print("two impacted sources -> one request -> one matched receipt")


def test_fail_closed(deployed, published):
    d = published
    with deployed.begin() as conn:
        with pytest.raises(InvalidRecord):
            affected(conn, uuid4(), d["stops"][0])
        with pytest.raises(InvalidRecord):
            record_receipt(conn, d["org"], d["delivery"], d["ack"])
        with pytest.raises(InvalidRecord):
            draft(conn, d, 3, d["items"])
        assert not conn.scalar(text("""
            SELECT count(*) FROM p032_v1.use_target t JOIN p032_v1.draft_version d
            ON d.id=t.draft_version_id WHERE d.work_id=:work AND d.revision=3
        """), d)


def test_incomplete_manifest_and_parent_mismatch(deployed, published):
    d = published
    with deployed.begin() as conn:
        for n, item in enumerate(d["items"]):
            permit = decide(conn, item.scope, expected=2, allow=True, person=d["person"],
                            reason=proof(conn, d, "permit_reason", item.permit.scope))
            uid = uuid4()
            d["items"][n] = replace(item, id=uid, permit=permit, parent=item.id,
                                    proof=proof(conn, d, "actual_use", uid),
                                    mapping=proof(conn, d, "use_mapping", uid))
        with pytest.raises(InvalidRecord, match="incomplete manifest"):
            draft(conn, d, 3, d["items"][:1])
        with pytest.raises(InvalidRecord, match="unrelated parent"):
            draft(conn, d, 4, d["items"])
        assert not conn.scalar(text("""
            SELECT count(*) FROM p032_v1.use_target t JOIN p032_v1.draft_version v
            ON v.id=t.draft_version_id WHERE v.work_id=:work AND v.revision>2
        """), d)


def test_missing_and_replaced_submission_items(deployed, published):
    d = published
    with deployed.begin() as conn:
        stop, _ = d["stops"]
        def report():
            result = affected(conn, d["org"], stop)
            assert result["deliveries"] == {d["delivery"]: "review"}
            return result["submission_gaps"].get(d["submission"], [])

        assert report() == []
        conn.execute(text("DELETE FROM p032_v1.submission_item WHERE submission_id=:submission AND pos=1"), d)
        assert report() == ["count_or_position", "missing_use"]
        conn.execute(text("""
            INSERT INTO p032_v1.submission_item VALUES (:submission,1,:initial,:u)
        """), dict(d, u=d["items"][1].id))
        assert report() == ["missing_use", "foreign_use"]


def test_loopback_web(deployed, published):
    d = published
    secret = secrets.token_urlsafe(32)
    with deployed.begin() as conn:
        conn.execute(text("CREATE ROLE impact_reader LOGIN"))
        conn.execute(text("GRANT USAGE ON SCHEMA p032_v1 TO impact_reader"))
        conn.execute(text("GRANT SELECT ON public.platform858_revision TO impact_reader"))
        for name in ("suspension permit_scope asset_version asset applicability permit_decision "
                     "evidence actual_use use_target submission_item delivery withdrawal "
                     "edition submission version_ref").split():
            conn.execute(text(f"GRANT SELECT ON p032_v1.{name} TO impact_reader"))
        conn.exec_driver_sql("ALTER ROLE impact_reader PASSWORD '" + secret + "'")
    engine = create_engine(deployed.url.set(username="impact_reader", password=secret),
                           hide_parameters=True, connect_args={"connect_timeout": 2})
    access = ImpactAccess(engine, d["org"], secrets.token_urlsafe(32))
    try:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            app = create_app(impact=access)
            server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="error"))
            thread = Thread(target=server.run, kwargs={"sockets":[sock]}, daemon=True)
            thread.start()
            try:
                deadline = time.monotonic()+10
                while not server.started:
                    assert thread.is_alive() and time.monotonic()<deadline
                    time.sleep(0.02)
                with httpx.Client(base_url=f"http://127.0.0.1:{sock.getsockname()[1]}",
                                  trust_env=False, timeout=5) as client:
                    assert client.get("/api/v1/health/ready").json()["revision"] == "0003"
                    path = f"/api/v1/suspensions/{d['stops'][0]}/impact"
                    assert client.get(path).status_code == 401
                    client.headers["Authorization"] = "Bearer " + access.token
                    assert client.get(f"/api/v1/suspensions/{uuid4()}/impact").status_code == 404
                    res = client.get(path)
                    assert res.headers["cache-control"] == "no-store"
                    assert res.json()["deliveries"] == {str(d["delivery"]):"review"}
                    assert len(res.json()["uses"]) == 2
                    with deployed.begin() as conn:
                        conn.execute(text("REVOKE SELECT ON p032_v1.actual_use FROM impact_reader"))
                    assert client.get(path).status_code == 503
                    assert client.get("/api/v1/health/ready").status_code == 503
                    assert client.get("/api/v1/health/live").status_code == 200
            finally:
                server.should_exit = True
                thread.join(timeout=6)
                assert not thread.is_alive()
    finally:
        engine.dispose()
    print("loopback: authenticated impact 200, missing 404, anonymous 401, server stopped")
