"""AC10–AC12. Immutable approvals, late channel evidence and in-scope follow-up."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime
from uuid import uuid4

import pytest
from desk_lab import payload
from sourcing_lab import (
    Browser,
    brief,
    database,
    deployed,
    desk_db,
    draft,
    edit_payload,
    engine,
    file,
    local,
    materials,
    migrated,
    release,
    reporting,
    room,
    sample,
    scenario,
    search,
    serve,
    setup,
    source_db,
    vectors,
)
from sqlalchemy import text


def approve(b, label, *, opened=False):
    if not opened:
        brief(b, label)
    path, row = draft(b, label)
    b.post("editor", path + "submissions", edit_payload(row))
    submitted = b.read("reviewer", label)
    b.post(
        "reviewer",
        path + "reviews",
        dict(payload(submitted), accepted=True, position="最终版", reason="原片完整、对象及渠道已核"),
    )
    return path, b.read("reviewer", label)


def send(b, label):
    path, row = approve(b, label)
    b.post("reviewer", path + "deliveries", dict(payload(row), approval=row["approval"]), code=202)
    return b.read("reviewer", label)


def check(b, label):
    w = b.read("reviewer", label)
    return b.post(
        "reviewer",
        "deliveries/" + w["delivery"] + "/checks",
        dict(payload(w), work=w["work"], evidence=w["simulated"]),
    )["state"]


def list_sources(b, role):
    r = b.get(role, "rights")
    assert r.status_code == 200
    snap = r.json()
    b.csrf[role] = snap["csrf"]
    return snap["sources"]


def stop(b, name):
    item = next(i for i in list_sources(b, "manager") if name in i["title"])
    path = "rights/sources/" + item["version"] + "/stops"
    request = {
        "expected_revision": item["rev"],
        "binding": item["binding"],
        "reason": "合成练习，停用本期营销整理版",
    }
    b.post("teacher", path, request, code=404)
    b.post("manager", path, dict(request, binding="0" * 64), code=409)
    key = str(uuid4())
    result = b.post("manager", path, request, key)
    assert b.post("manager", path, request, key)["replayed"]
    b.post("manager", path, request, code=409)
    return result["resource_id"]


def follow(b, label):
    item = next(w for p in list_sources(b, "reviewer") for w in p["works"] if w["label"] == label)
    (event,) = item["events"]
    return (
        "rights/works/" + item["work"] + "/",
        {"suspension": item["suspension"], "submission": event["submission"], "delivery": event["delivery"]},
        event,
    )


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
def test_redirect(room):
    desk, tokens, _ = room
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        release(b, "讲义")
        path, prior = approve(b, "XHS-A")
        old = dict(payload(prior), approval=prior["approval"])
        redirect = dict(old, target="WX-A", reason="改为公众号长文")
        b.post("editor", path + "redirects", dict(redirect, target="XHS-B"), code=409)
        b.post("editor", path + "redirects", dict(redirect, target="DY-A"), code=409)
        key = str(uuid4())
        assert b.post("editor", path + "redirects", redirect, key)["state"] == "redirected"
        assert b.post("editor", path + "redirects", redirect, key)["replayed"]
        assert b.read(slot="XHS-A")["destination"] == "WX-A"
        b.post("reviewer", path + "deliveries", old, code=409)
        b.post("editor", path + "drafts", dict(edit_payload(prior), patch={"title": "旧窗口"}), code=409)
        new = b.read(slot="WX-A")
        assert new["state"] == "brief" and not new.get("approval") and not new.get("draft")
        assert new["brief"]["question"] == prior["brief"]["question"]
        target, signed = approve(b, "WX-A", opened=True)
        assert signed["approval"] != prior["approval"] and signed["content"] != prior["content"]
        b.post("reviewer", target + "deliveries", dict(payload(signed), approval=prior["approval"]), code=409)
        b.post(
            "reviewer", target + "deliveries", dict(payload(signed), approval=signed["approval"]), code=202
        )
        assert check(b, "WX-A") == "confirmed"
        with desk.engine.begin() as c:
            local(c)
            assert (
                c.scalar(
                    text("SELECT count(*) FROM approval WHERE id=ANY(CAST(:ids AS uuid[]))"),
                    {"ids": [prior["approval"], signed["approval"]]},
                )
                == 2
            )
            assert (
                c.scalar(
                    text("SELECT count(*) FROM delivery WHERE approval_id=:id"), {"id": prior["approval"]}
                )
                == 0
            )
    print("AC10 prior signatures preserved, old delivery blocked, new channel independently reviewed")


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
def test_suspension_and_receipts(room):
    desk, tokens, _ = room
    # A simulated channel can deliver success before or after the stop. Its acknowledgment arrives later.
    timings = {"XHS-A": -1, "WX-A": 1, "ZH-A": None}
    slots = {k: replace(s, receipt_scenarios=()) if k in timings else s for k, s in desk.slots.items()}
    desk = replace(desk, slots=slots)
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        assert b.get("editor", "rights").status_code == 404
        release(b, "讲义")
        release(b, "V-01")
        release(b, "V-02")
        sent = {name: send(b, name) for name in timings}
        send(b, "WX-B")
        assert check(b, "WX-B") == "confirmed"
        send(b, "BL-B")
        assert [check(b, "BL-B") for _ in range(3)] == ["unknown", "mismatch", "confirmed"]
        history = b.read("reviewer", "BL-B")["observations"]
        assert [r["verdict"] for r in history] == ["unknown", "mismatch", "matched"]
        assert not history[0]["occurred_at"] and all(i["recorded_at"] for i in history)
        # Only previewed sources must not create actual uses under this version.
        brief(b, "ZH-B")
        inspected = b.read(slot="ZH-B")
        assert inspected["state"] == "brief" and inspected["source"]["fact"] and not inspected["draft"]
        independent = approve(b, "DY-A")
        stop_id = stop(b, "讲义")
        assert b.read(slot="WX-B")["state"] == "blocked"
        assert b.read(slot="DY-A")["state"] == "signed"
        path, w = independent
        b.post("reviewer", path + "deliveries", dict(payload(w), approval=w["approval"]), code=202)
        assert check(b, "DY-A") == "confirmed"
        with desk.engine.begin() as c:
            local(c)
            for label, offset in timings.items():
                c.execute(
                    text("""INSERT INTO evidence
                    SELECT gen_random_uuid(),:org,:env,'simulation','simulated_channel_receipt',d.id,
                      d.channel||'|'||d.edition_id::text||'|'||e.digest,
                      p.valid_from+CAST(:delta AS integer)*interval '1 minute',p.valid_from+interval '3 minutes'
                    FROM delivery d JOIN evidence e ON d.snapshot_ref=e.id JOIN suspension s ON s.id=:sid
                    JOIN permit_decision p ON (p.scope_id,p.rev)=(s.scope_id,s.rev)
                    WHERE d.id=:did"""),
                    {
                        "org": desk.org,
                        "env": desk.environment,
                        "delta": offset,
                        "sid": stop_id,
                        "did": sent[label]["delivery"],
                    },
                )
        p = next(v for v in list_sources(b, "manager") if v["state"] == "stopped")
        assert p["pending"] == 4 and not p["gaps"] and not p["outside"]
        assert {w["label"] for w in p["works"]} == set(timings) | {"WX-B"}
        for label, outcome in zip(timings, ("withdraw", "incident", "investigate"), strict=True):
            route, args, event = follow(b, label)
            b.post("reviewer", route + "verify", dict(args, evidence=str(uuid4())), code=409)
            body = dict(args, evidence=event["observation"])
            result = b.post("reviewer", route + "verify", body)
            assert result["state"] == outcome
            b.post("reviewer", route + "verify", body, code=409)
            evt = follow(b, label)[2]
            assert evt["incident"] == (outcome == "incident") and len(evt["history"]) == 1
            history = evt["history"][0]
            received = datetime.fromisoformat(history["received_at"])
            stopped = datetime.fromisoformat(p["stopped_at"])
            assert (received - stopped).total_seconds() == 180
            if outcome != "investigate":
                assert (
                    datetime.fromisoformat(history["occurred_at"]) - stopped
                ).total_seconds() == 60 * timings[label]
            if outcome == "investigate":
                b.post("reviewer", route + "withdraw", args, code=409)
                assert evt["state"] == "investigate" and evt["ack"] is None
        route, args, event = follow(b, "WX-B")
        b.post("manager", route + "withdraw", args, code=404)
        with ThreadPoolExecutor(2) as pool:
            replies = list(
                pool.map(lambda _: b.post("reviewer", route + "withdraw", args, code=(200, 409)), range(2))
            )
        assert sorted(replies) == [200, 409]
        for name in ("WX-B", "WX-A", "XHS-A"):
            path, args, evt = follow(b, name)
            assert evt["state"] == "requested"
            b.post("reviewer", path + "receipts", dict(args, evidence=str(uuid4())), code=409)
            command = dict(args, evidence=evt["ack"])
            key = str(uuid4())
            assert b.post("reviewer", path + "receipts", command, key)["state"] == "withdrawn"
            assert b.post("reviewer", path + "receipts", command, key)["replayed"]
            assert follow(b, name)[2]["received"]
        p = next(v for v in list_sources(b, "manager") if v["state"] == "stopped")
        assert p["pending"] == 1
        print(
            "AC11,12 history, 09:59/10:01/unknown observed 10:03 relative, three withdrawn, one unresolved, independent sent"
        )


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
@pytest.mark.parametrize("channel", ["chrome", "msedge"])
def test_rights_browser(room, channel):
    desk, tokens, _ = room
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        release(b, "讲义")
        approve(b, "XHS-A")
        send(b, "XHS-B")
        assert check(b, "XHS-B") == "confirmed"
        send(b, "ZH-A")
        scenario(client, tokens, channel, "rights", ["manager", "editor", "reviewer"])
        first = follow(b, "XHS-B")[2]
        second = follow(b, "ZH-A")[2]
        assert first["state"] == second["state"] == "withdrawn"
        assert first["requested"] and second["received"]
        assert b.read(slot="WX-A")["state"] == "blocked"
        assert not list_sources(b, "manager")[0]["pending"]


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
def test_gap_and_missing_withdraw_receipt(room):
    desk, tokens, _ = room
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        release(b, "讲义")
        row = send(b, "WX-B")
        assert check(b, "WX-B") == "confirmed"
        with desk.engine.begin() as c:
            local(c)
            assert (
                c.execute(
                    text("DELETE FROM submission_item WHERE submission_id=:sid AND pos=1"),
                    {"sid": row["submission"]},
                ).rowcount
                == 1
            )
        stop(b, "讲义")
        item = list_sources(b, "manager")[0]
        assert item["gaps"] == 1 and item["works"][0]["label"] == "WX-B" and item["pending"] == 1
        assert not list_sources(b, "limited")
        path, args, event = follow(b, "WX-B")
        b.post("limited", path + "withdraw", args, code=404)
        assert event["state"] == "withdraw"
        key = str(uuid4())
        b.post("reviewer", path + "withdraw", args, key)
        event = follow(b, "WX-B")[2]
        with desk.engine.begin() as c:
            local(c)
            # Synthetic channel loses the independent acknowledgment before it can be read.
            assert (
                c.execute(
                    text("DELETE FROM evidence WHERE id=:id AND kind='withdraw_receipt'"),
                    {"id": event["ack"]},
                ).rowcount
                == 1
            )
        assert b.post("reviewer", path + "withdraw", args, key)["replayed"]
        assert follow(b, "WX-B")[2]["ack"] is None
        b.post("reviewer", path + "withdraw", args, code=409)
        b.post("reviewer", path + "receipts", dict(args, evidence=event["ack"]), code=409)
        assert list_sources(b, "manager")[0]["pending"] == 1
        with desk.engine.begin() as c:
            local(c)
            assert (
                c.scalar(
                    text("SELECT count(*) FROM withdrawal WHERE delivery_id=:d AND receipt_ref IS NULL"),
                    {"d": row["delivery"]},
                )
                == 1
            )
    print("AC12 gaps found through actual target, missing acknowledgment held, no implicit resend")


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
def test_channel_race_with_dispatch(room):
    desk, tokens, _ = room
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        release(b, "讲义")
        path, w = approve(b, "XHS-A")
        prior = dict(payload(w), approval=w["approval"])
        with ThreadPoolExecutor(2) as pool:
            sending = pool.submit(b.post, "reviewer", path + "deliveries", prior, code=(202, 409))
            moving = pool.submit(
                b.post,
                "editor",
                path + "redirects",
                dict(prior, target="WX-A", reason="测试竞争"),
                code=(200, 409),
            )
            statuses = (sending.result(), moving.result())
        assert statuses in ((202, 409), (409, 200))
        moved = statuses[1] == 200
        assert b.read(slot="WX-A")["state"] == ("brief" if moved else "new")
        assert b.read(slot="XHS-A")["state"] == ("redirected" if moved else "unknown")
        b.post("reviewer", path + "deliveries", prior, code=409)
        print("AC10 race: move or send, exactly one", statuses)


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
def test_supplement_is_not_a_redirect(room):
    desk, tokens, _ = room
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        release(b, "讲义")
        receipt = brief(b, "XHS-A", "attachments", [])
        w = b.read(slot="XHS-A")
        path = "works/" + w["work"] + "/"
        note = "先讲等宽条件，再画宽度变化的反例"
        b.post(
            "editor",
            path + "supplements",
            {
                "channel": "XHS",
                "expected_revision": 1,
                "brief": receipt["resource_id"],
                "manual": note,
                "attachments": [w["source"]["version"]],
            },
        )
        fresh = b.read(slot="XHS-A")
        assert fresh["state"] == "brief" and fresh["revision"] == 2 and fresh["brief"]["manual"] == note
        _, signed = approve(b, "XHS-A", opened=True)
        command = dict(payload(signed), approval=signed["approval"], target="WX-A", reason="调整交付形式")
        b.post("editor", path + "redirects", command)
        prior = b.read(slot="XHS-A")
        assert prior["state"] == "redirected" and prior["revision"] == 3
        target = b.read(slot="WX-A")
        assert target["state"] == "brief" and target["revision"] == 1 and target["brief"]["manual"] == note
        assert target["brief"]["mode"] == "attachments" and not target["brief"]["missing"]
        print("AC02+10 supplement V2 keeps manual notes, channel change V3 requires a new edition")
