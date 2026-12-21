"""W07/W08 simulated sales, payments and corrections, all inputs independent of live systems."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from app import enrollment, market, results
from app.campaign import Operator
from desk_lab import login, payload
from rights_lab import approve, check, send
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

FIRST = datetime.fromisoformat("2026-11-01T00:00:00+08:00")
AFTER = datetime.fromisoformat("2026-12-01T00:00:00+08:00")
END = datetime.fromisoformat("2026-12-13T00:00:00+08:00")

# MKT-01 is isolated from both INT-01 and MKT-REV-01. No real student or payment identifiers.
INBOX = (
    ("同名甲", ("XHS-A",), ("dm", "wechat"), (("P01", 50000, None), ("P02", 148000, None))),
    ("同名甲", ("XHS-B",), ("dm",), ()),
    ("练习丙", ("WX-A",), ("wechat",), (("P03", 168000, None), ("P04", 20000, "P03"))),
    ("练习丁", ("ZH-B",), ("dm",), ()),
    ("练习戊", ("BL-A", "DY-B"), ("wechat",), (("P05", 198000, None),)),
    ("练习己", ("DY-A",), ("dm",), ()),
    ("练习庚", ("BL-B",), ("wechat",), (("P06", 198000, None), ("P07", 198000, "P06"))),
    ("练习辛", (), ("wechat",), (("P08", 168000, None),)),
)
PAID = {"M01", "M03", "M05", "M07", "M08"}


def configure(c, desk, tokens, d):
    local(c)
    c.execute(text("SET LOCAL lock_timeout='3s'"))
    slots = desk.slots
    batch = {}
    staff = {}
    for n, (name, sources, channels, receipts) in enumerate(INBOX, 1):
        case = desk.intake.case if n == 1 else uuid4()
        if n > 1:
            p = uuid4()
            from campaign_lab import proof

            c.execute(
                text("INSERT INTO prospect VALUES(:p,:org,:ref)"),
                {"p": p, "org": desk.org, "ref": proof(c, d, "prospect", p)},
            )
            c.execute(
                text("INSERT INTO enrollment_case VALUES(:id,:org,:term,:course,:p)"), dict(d, id=case, p=p)
            )
        ids = []
        for j, channel in enumerate(channels):
            uid = uuid4()
            ids.append(uid)
            # The inbox arrives with claimed labels only. A work becomes attributable after verified delivery.
            work = None
            ev = Operator(desk.org, d["person"], "intake", frozenset(), desk.environment).proof(
                c, "contact", uid, market.desk.fingerprint([str(uid), channel, list(sources)])
            )
            c.execute(
                text("INSERT INTO contact VALUES(:uid,:channel,:work,:t,:ref)"),
                {
                    "uid": uid,
                    "work": work,
                    "channel": channel,
                    "t": FIRST + timedelta(days=n, hours=j + 8),
                    "ref": ev,
                },
            )
        slips = tuple(
            market.Receipt(no, value, FIRST + timedelta(days=15 + n, hours=j + 11), orig)
            for j, (no, value, orig) in enumerate(receipts)
        )
        batch[f"M{n:02}"] = market.Applicant(case, name, tuple(ids), sources, slips)
    assigned = frozenset(a.case for a in batch.values())
    assignments = dict(desk.assignments)
    export_scope = uuid4()
    for account, (key, duty, targets) in list(assignments.items()):
        if duty in ("admissions", "cashier"):
            assignments[account] = (key, duty, assigned)
            who = c.scalar(text("SELECT person_id FROM account WHERE id=:id"), {"id": account})
            staff[who] = "顾问甲" if duty == "admissions" else "核款甲"
        if duty == "editor":
            assignments[account] = (key, duty, targets | {d["term"], d["course"]})
    for token, duty, title in (
        ("sales2", "admissions", "顾问乙"),
        ("sales3", "admissions", "顾问丙"),
        ("cash2", "cashier", "核款乙"),
        ("lead", "coordinator", "接待主管"),
        ("analyst", "analyst", "数据专员"),
        ("director", "director", "经营负责人"),
    ):
        account, key, tokens[token] = login(c, d)
        person = c.scalar(text("SELECT person_id FROM account WHERE id=:id"), {"id": account})
        staff[person] = title
        targets = frozenset([d["term"], d["course"]]) if duty in ("analyst", "director") else assigned
        if duty == "analyst":
            targets = targets | {export_scope}
        assignments[account] = (key, duty, targets)
    settings = market.Market(
        d["term"],
        d["course"],
        d["issuer"],
        batch,
        {name: FIRST + timedelta(hours=8, minutes=i) for i, name in enumerate(slots)},
        FIRST,
        AFTER,
        END,
        uuid4(),
        uuid4(),
        staff,
        export_scope,
        uuid4(),
    )
    configured = replace(desk, market=settings, assignments=assignments)
    return results.initialize(c, configured), tokens, d


@pytest.fixture
def reception(room):
    desk, tokens, d = room
    with desk.engine.begin() as c:
        return configure(c, desk, tokens, d)


def rows(b, role="admissions"):
    result = b.get(role, "reception")
    assert result.status_code == 200
    body = result.json()
    b.csrf[role] = body["csrf"]
    return {row["label"]: row for row in body["items"]}


def item(b, name, role="admissions"):
    return rows(b, role)[name]


def url(row, action):
    return f"reception/{row['case']}/{action}"


def reason(v=0):
    return {"expected_revision": v, "reason": "已核本组合成来源与记录"}


def link(b, entry, contact, code=200):
    return b.post(
        "admissions", url(entry, "links"), dict(reason(contact["revision"]), contact=contact["id"]), code=code
    )


def cash(b, row, number, cents, *, role="cashier", code=200):
    return b.post(role, url(row, "post"), {"number": number, "cents": cents}, code=code)


def register(b, row, *, consult=True, attribute=True):
    for t in row["contacts"]:
        link(b, row, t)
    if consult:
        b.post("admissions", url(row, "consult"), reason())
    if attribute:
        b.post("admissions", url(row, "attribute"), reason())


def prepare_two(b):
    release(b, "讲义")
    for label in ("XHS-A", "XHS-B"):
        send(b, label)
        assert check(b, label) == "confirmed"


def resign(c, desk, staff):
    local(c)
    person = next(k for k, v in desk.market.staff.items() if v == staff)
    scope = c.scalar(
        text("SELECT id FROM identity_scope WHERE kind='member' AND person_id=:p AND scope_key=:g"),
        {"p": person, "g": desk.group},
    )
    c.execute(
        text("""INSERT INTO identity_decision(scope_id,rev,prev_rev,allowed,valid_from,actor_id,basis_ref,recorded_at)
        SELECT scope_id,2,1,false,clock_timestamp(),actor_id,basis_ref,clock_timestamp()
        FROM identity_decision WHERE scope_id=:scope AND rev=1"""),
        {"scope": scope},
    )
    c.execute(text("UPDATE identity_scope SET current_rev=2 WHERE id=:scope"), {"scope": scope})
    return scope


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
def test_inbox(reception):
    desk, tokens, _ = reception
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        assert b.get("editor", "reception").status_code == 404
        first = item(b, "M01")
        second = item(b, "M02")
        assert first["alias"] == second["alias"] and first["case"] != second["case"]
        link(b, first, first["contacts"][0], 409)
        prepare_two(b)
        link(b, first, first["contacts"][0])
        link(b, second, first["contacts"][1])
        assert not item(b, "M01")["linked"]
        b.post("admissions", url(first, "consult"), reason(), code=409)
        wrong = item(b, "M01")["contacts"][1]
        assert wrong["owner"] == "M02"
        assert link(b, first, wrong)["state"] == "corrected_link"
        link(b, first, wrong, 409)
        assert item(b, "M01")["linked"] and not item(b, "M02")["linked"]
        b.post("admissions", url(first, "consult"), reason())
        b.post("admissions", url(first, "consult"), reason(), code=409)
        b.post("sales2", url(first, "note"), reason(1), code=409)
        offer = b.post("admissions", url(first, "offer"), reason(1))
        b.post("admissions", url(first, "note"), reason(1))

        def accept(role):
            return b.post(
                role, url(first, "accept"), dict(reason(1), offer=offer["resource_id"]), code=(200, 409)
            )

        with ThreadPoolExecutor(2) as workers:
            results = list(workers.map(accept, ["sales2", "sales3"]))
        assert sorted(results) == [200, 409]
        winner = ("sales2", "sales3")[results.index(200)]
        b.post("admissions", url(first, "note"), reason(2), code=409)
        b.post(winner, url(first, "note"), reason(2))
        before = item(b, "M01")
        assert before["revision"] == 2 and not before["own"] and len(before["notes"]) == 3
        b.post(winner, url(first, "offer"), reason(2))
        with desk.engine.begin() as c:
            resign(c, desk, before["handler"])
        assert b.get(winner, "reception").status_code == 404
        orphan = item(b, "M01")
        assert orphan["removed"] and orphan["offer"] is None
        assert list(rows(b, "lead")) == ["M01"] and "contacts" not in item(b, "M01", "lead")
        assigned = b.post("lead", url(first, "reassign"), reason(2))
        b.post("admissions", url(first, "accept"), dict(reason(2), offer=assigned["resource_id"]))
        assert not rows(b, "lead")
        b.post("admissions", url(first, "note"), reason(3))
        unknown = item(b, "M08")
        register(b, unknown)
        assert item(b, "M08")["attribute"] == "unknown"
        print(
            "AC13 independent contacts, corrected identity, two acceptors, removed member, lead reassignment"
        )


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
@pytest.mark.parametrize("early", [True, False])
def test_finance(reception, early):
    desk, tokens, _ = reception
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        m = desk.market
        first = item(b, "M01", "cashier")
        assert "contacts" not in first and "notes" not in first
        assert "disputes" not in item(b, "M01")

        def money():
            with desk.engine.begin() as c:
                local(c)
                user = Operator(
                    desk.org, next(iter(m.staff)), "analyst", frozenset([m.term, m.course]), desk.environment
                )
                records = enrollment.totals(c, user, m.term, m.course)
                return sum(r.net for r in records), sum(r.people for r in records)

        cash(b, first, "P001", 50000, code=409)
        cash(b, first, "P01", 50001, code=409)
        cash(b, first, "P01", 50000, role="admissions", code=404)
        b.post("cashier", url(first, "enroll"), reason(), code=404)
        if early:
            b.post("admissions", url(first, "enroll"), reason())
            assert money() == (0, 0)
        assert cash(b, first, "P01", 50000)["state"] == "accept"
        if not early:
            assert money() == (50000, 0)
            b.post("admissions", url(first, "enroll"), reason())
        assert money() == (50000, 1)
        release(b, "讲义")
        send(b, "XHS-A")
        assert check(b, "XHS-A") == "confirmed"
        register(b, item(b, "M01"))
        assert money() == (50000, 1) and item(b, "M01")["revision"] == 1
        with ThreadPoolExecutor(3) as pool:
            outcomes = list(pool.map(lambda _: cash(b, first, "P02", 148000)["state"], range(3)))
        assert sorted(outcomes) == ["accept", "reuse", "reuse"] and money() == (198000, 1)
        dispute = cash(b, first, "P02", 148001)
        assert dispute["state"] == "conflict" and money() == (198000, 1)
        assert cash(b, first, "P02", 148001)["resource_id"] == dispute["resource_id"]
        assert len(item(b, "M01", "cashier")["disputes"]) == 1
        data = {"conflict": dispute["resource_id"], "reason": "对照原号，异额报告驳回"}
        b.post("cashier", url(first, "resolve-conflict"), data, code=409)
        b.post("cash2", url(first, "resolve-conflict"), data)
        b.post("cash2", url(first, "resolve-conflict"), data, code=409)
        assert item(b, "M01", "cashier")["disputes"][0]["complete"]
        assert cash(b, first, "P02", 148001)["state"] == "retained"
        refund = item(b, "M07", "cashier")
        b.post("admissions", url(refund, "enroll"), reason())
        cash(b, refund, "P07", 198000, code=409)
        cash(b, refund, "P06", 198000)
        assert money() == (396000, 2)
        assert cash(b, refund, "P07", 198000)["state"] == "refunded"
        assert cash(b, refund, "P07", 198000)["state"] == "reuse" and money() == (198000, 1)
        print(
            "AC14 500+1480, payment first or enrollment first, race, independent conflict review, full refund",
            early,
        )


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
@pytest.mark.parametrize("channel", ["chrome", "msedge"])
def test_frontend(reception, channel):
    desk, tokens, _ = reception
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        prepare_two(b)
        scenario(client, tokens, channel, "reception", ["admissions", "sales2", "cashier", "cash2"])
        row = item(b, "M01")
        assert row["net"] == 198000 and row["enrolled"] and row["source"] == "XHS-A"
        assert len(row["notes"]) == 2 and len(row["contacts"]) == 2 and row["handler"] == "顾问乙"
        assert item(b, "M07", "cashier")["net"] == 0
        assert item(b, "M01", "cashier")["disputes"][0]["complete"]


def publication(b, desk):
    for source in ("讲义", "V-01", "V-02"):
        release(b, source)
    for label in desk.slots:
        if label != "DY-B":
            send(b, label)
        else:
            brief(b, label)
            path, old = draft(b, label)
            assert old["assessment"]["issues"][0]["code"] == "condition"
            b.post("editor", path + "submissions", edit_payload(old))
            review = b.read("reviewer", label)
            rejected = dict(
                payload(review), accepted=False, position="00:00", reason="等宽条件缺失，补前提后重制"
            )
            b.post("reviewer", path + "reviews", rejected)
            b.post("editor", path + "drafts", dict(edit_payload(old), patch={"release": "DY-B"}))
            current = b.read(slot=label)
            assert current["revision"] == 2 and current["draft"] != old["draft"]
            b.post("editor", path + "submissions", edit_payload(current))
            b.post("reviewer", path + "reviews", rejected, code=409)
            done = b.read("reviewer", label)
            b.post(
                "reviewer",
                path + "reviews",
                dict(payload(done), accepted=True, position="00:00", reason="等宽限定与字幕已补齐"),
            )
            signed = b.read("reviewer", label)
            b.post(
                "reviewer", path + "deliveries", dict(payload(signed), approval=signed["approval"]), code=202
            )
        if label == "BL-B":
            assert [check(b, label), check(b, label)] == ["unknown", "mismatch"]
        assert check(b, label) == "confirmed"


def fill(b, desk, exclude=False):
    publication(b, desk)
    data = rows(b)
    for name, row in data.items():
        register(b, row, consult=name != "M06" and not (exclude and name == "M08"))
        if name in PAID:
            b.post("admissions", url(row, "enroll"), reason())
        for receipt in row["receipts"]:
            cash(b, row, receipt["number"], receipt["cents"])
    assert cash(b, data["M01"], "P02", 148000)["state"] == "reuse"
    return data


def board(b, role="analyst"):
    response = b.get(role, "results")
    assert response.status_code == 200
    item = response.json()
    b.csrf[role] = item["csrf"]
    for restricted in (
        "同名甲",
        "P01",
        "M05",
        "已核本组合成来源",
        "contact_id",
        "report_id",
        "prospect",
        "case_id",
        "manual_followup",
    ):
        assert restricted not in response.text
    return item


def freeze(b, rev, *, key=None, code=200):
    return b.post("analyst", "results/snapshots", {"expected_revision": rev}, key, code)


def amounts(row):
    return tuple(row[k] for k in ("people", "paid", "refunded", "net"))


def verify_snapshot(board, revision, bl=(0, 198000, 198000, 0), pending=(1, 198000, 0, 198000), bl_a=0, dy=0):
    assert board["current"] and not board["gaps"]
    assert len(board["rows"]) == revision
    value = board["rows"][-1]["summary"]
    assert (value["delivered"], value["contacts"], value["reached"]) == (10, 9, 8)
    assert (value["converted"], value["consulted"]) == ((3, 6) if revision == 1 else (4, 7))
    assert amounts(value["total"]) == (4, 930000, 218000, 712000)
    groups = {label: amounts(row) for label, row in value["channels"].items()}
    assert groups == {
        "XHS": (1, 198000, 0, 198000),
        "WX": (1, 168000, 20000, 148000),
        "ZH": (0, 0, 0, 0),
        "DY": (dy, 198000 * dy, 0, 198000 * dy),
        "BL": bl,
        "pending": pending,
        "unknown": (1, 168000, 0, 168000),
    }
    assert amounts(value["works"]["BL-B"]) == (0, 198000, 198000, 0)
    assert value["works"]["BL-A"]["people"] == bl_a
    assert value["works"]["DY-B"]["people"] == dy
    return value


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
def test_results(reception):
    desk, tokens, _ = reception
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        assert b.get("admissions", "results").status_code == 404
        assert b.get("director", "reception").status_code == 404
        b.post("editor", "results/snapshots", {"expected_revision": 0}, code=404)
        assert set(board(b)["gaps"]) == {"identity", "attribution", "ledger", "delivery"}
        freeze(b, 0, code=409)
        data = fill(b, desk, True)
        key = str(uuid4())
        first = freeze(b, 0, key=key)
        assert first["state"] == "frozen" and freeze(b, 0, key=key)["replayed"]
        verify_snapshot(board(b, "editor"), 1)
        b.post("admissions", url(data["M08"], "consult"), reason())
        assert not board(b, "director")["current"]
        with ThreadPoolExecutor(2) as pool:
            actions = list(pool.map(lambda _: freeze(b, 1, code=(200, 409)), range(2)))
        assert sorted(actions) == [200, 409]
        original = verify_snapshot(board(b), 2)
        posted = {"expected_revision": 2, "purpose": "reconcile", "scope": "channel_summary"}
        b.post("director", "results/exports", posted, code=404)
        b.post("analyst", "results/exports", dict(posted, scope="vouchers"), code=422)
        result = b.post("analyst", "results/exports", posted)
        exported = "results/exports/" + result["resource_id"]
        assert b.get("editor", exported).status_code == 404
        body = b.get("analyst", exported)
        assert body.status_code == 200 and "no-store" in body.headers["cache-control"]
        assert "total,4,930000,218000,712000" in body.text and "P02" not in body.text
        m05 = data["M05"]
        path = url(m05, "sources/resolve")
        change = dict(reason(1), source="BL-A", basis="sequence")
        b.post("admissions", path, change)
        assert freeze(b, 2)["state"] == "unchanged"
        assert verify_snapshot(board(b), 2) == original
        b.post("admissions", path, dict(change, basis="channel"))
        assert b.get("analyst", exported).status_code == 409
        freeze(b, 2)
        bl = (1, 396000, 198000, 198000)
        none = (0, 0, 0, 0)
        verify_snapshot(board(b), 3, bl, none)
        b.post("admissions", path, dict(reason(2), source="DY-B", basis="work"), code=409)
        b.post("admissions", path, dict(reason(2), source="BL-A", basis="work"))
        freeze(b, 3)
        verify_snapshot(board(b), 4, bl, none, 1)
        proposed = b.post(
            "admissions", url(m05, "sources/propose"), dict(reason(3), source="DY-B", basis="work")
        )
        ruling = dict(reason(3), proposal=proposed["resource_id"])
        b.post("admissions", url(m05, "approve"), ruling, code=409)
        verify_snapshot(board(b), 4, bl, none, 1)
        b.post("sales2", url(m05, "approve"), ruling)
        b.post("sales2", url(m05, "approve"), ruling, code=409)
        freeze(b, 4)
        final = board(b, "director")
        verify_snapshot(final, 5, pending=none, dy=1)
        assert final["rows"][1]["summary"] == original
        assert not board(b, "analyst")["download"]
        with desk.engine.begin() as c:
            local(c)
            assert (
                c.scalar(
                    text(
                        "SELECT count(*) FROM snapshot_source JOIN report_snapshot s ON s.id=snapshot_id WHERE series_id=:id"
                    ),
                    {"id": desk.market.series},
                )
                == 30
            )
            assert (
                c.scalar(
                    text(
                        "SELECT count(*) FROM audit_record WHERE action_key='results.download' AND subject_ref=:key"
                    ),
                    {"key": result["resource_id"]},
                )
                == 1
            )
        export_key = str(uuid4())
        last = b.post("analyst", "results/exports", dict(posted, expected_revision=5), export_key)
        link = "results/exports/" + last["resource_id"]
        assert b.get("analyst", link).status_code == 200
        with desk.engine.begin() as c:
            local(c)
            from app.impact import InvalidRecord

            with c.begin_nested() as transaction:
                latest = results.archive(c, desk)[-1]
                assert (
                    c.execute(
                        text("""UPDATE desk_document SET body='{}'::jsonb WHERE version_id=(
                    SELECT fact_ref FROM snapshot_source WHERE snapshot_id=:id AND role_key='ledger')"""),
                        {"id": latest.id},
                    ).rowcount
                    == 1
                )
                with pytest.raises(InvalidRecord):
                    results.replay(c, desk, latest)
                transaction.rollback()
            assert results.replay(c, desk, latest)["total"] == original["total"]
            resign(c, desk, "数据专员")
        assert b.get("analyst", link).status_code == 404
        assert b.get("analyst", "operations/current", export_key).status_code == 404
        assert b.get("analyst", "results").status_code == 404
        verify_snapshot(board(b, "director"), 5, pending=none, dy=1)
        print("AC15 MKT-01 paid 9300 refunded 2180 net 7120 people 4, 3/6 to 4/7, five immutable editions")


IDEA = {
    "audience": "备考强化期同学",
    "hypothesis": "先示范反例是否能引出更多有效提问",
    "variable": "开场顺序",
}


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
def test_matched_windows(reception):
    desk, tokens, _ = reception
    with serve(desk=desk) as client:
        b = Browser(client, tokens)

        def advance(n):
            body = {"expected_revision": n}
            b.post("analyst", "results/review/advance", body)
            b.post("analyst", "results/review/advance", body, code=409)
            return board(b, "editor")["review"]

        def proposal(action, n, rev=1, status=200, role="editor", **more):
            return b.post(
                role,
                "results/review/" + action,
                dict(expected_revision=n, idea_revision=rev, **more),
                code=status,
            )

        assert board(b, "director")["review"]["revision"] == 0
        b.post("editor", "results/review/advance", {"expected_revision": 0}, code=404)
        b.post("analyst", "results/review/advance", {"expected_revision": 0, "consulted": 9999}, code=422)
        first = advance(0)
        assert first["last_valid"] is None and first["frames"][0]["windows"]["24"]["states"] == [
            "ready",
            "unconfirmed",
        ]
        proposal("idea", 1, 0, 409, **IDEA)
        next_frame = advance(1)["frames"][-1]
        assert [r["count"] for r in next_frame["cumulative"]] == [12, 7]
        assert next_frame["subjects"][1]["start"] == "2026-12-09T10:00:00+08:00"
        assert next_frame["windows"]["24"]["counts"] == [5, 7]
        assert next_frame["windows"]["72"]["counts"] is None and not next_frame["windows"]["24"]["cost_known"]
        proposal("idea", 2, 0, **IDEA)
        proposal("idea", 2, 0, 409, **IDEA)
        proposal("submit", 2, status=409)
        missing = advance(2)
        assert missing["frames"][-1]["windows"]["72"]["states"] == ["ready", "incomplete"]
        proposal("submit", 3, status=409)
        stale = advance(3)
        assert stale["frames"][-1]["windows"]["24"]["counts"] is None
        assert stale["last_valid"] == missing["frames"][-1]["at"]
        proposal("submit", 4, status=409)
        proposal("idea", 4, 1, 409, **IDEA)
        extended = advance(4)
        assert extended["frames"][1] == next_frame
        assert extended["frames"][-1]["step"] == "extension"
        assert extended["frames"][-1]["windows"]["72"]["counts"] == [12, 10]
        proposal("submit", 4, status=409)
        proposal("submit", 5)
        proposal("submit", 5, status=409)
        proposal("choose", 5, status=404, direction="没有此权限")
        proposal("choose", 5, role="director", direction="采纳为下一轮对照")
        assert board(b, "editor")["review"]["choice"] == "采纳为下一轮对照"
        proposal("choose", 5, status=409, role="director", direction="第二次")
        assert not board(b)["rows"]
        print("AC16 MKT-REV-01 first-day 5/7, unequal cumulative 12/7, blocked until separate extension")


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
@pytest.mark.parametrize("channel", ["chrome", "msedge"])
def test_reports_ui(reception, channel):
    desk, tokens, _ = reception
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        fill(b, desk)
        scenario(client, tokens, channel, "results", ["analyst", "director", "editor", "admissions"])
        end = board(b)
        assert len(end["rows"]) == 2 and end["current"]
        assert end["review"]["choice"] == "同一受众验证开场顺序"
        assert amounts(end["rows"][0]["summary"]["total"]) == (4, 930000, 218000, 712000)
        assert end["rows"][0]["summary"]["total"] == end["rows"][1]["summary"]["total"]

@pytest.mark.parametrize("setup", ["batch"], indirect=True)
def test_held_restore_does_not_reauthorize_pending_work(reception):
    """A valid new login may read the old receipt, but cannot revive an outstanding delegation."""
    import secrets
    from hashlib import sha256

    import psycopg
    from alembic import command
    from sourcing_lab import plan

    desk, tokens, _ = reception
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        data = fill(b, desk)
        one, five = data["M01"], data["M05"]
        key = str(uuid4())
        old = b.post("admissions", url(one, "offer"), reason(1), key)
        b.post("admissions", url(five, "sources/resolve"), dict(reason(1), source="BL-A", basis="work"))
        change = dict(reason(2), source="DY-B", basis="work")
        proposed = b.post("admissions", url(five, "sources/propose"), change)
        assert item(b, "M01", "sales2")["offer"] == old["resource_id"]
        assert item(b, "M05", "sales2")["proposal"]["id"] == proposed["resource_id"]
        with desk.engine.begin() as c:
            scope_id = resign(c, desk, "顾问甲")
        assert b.get("admissions", "operations/current", key).status_code == 404
        assert b.get("admissions", "reception").status_code == 404
        assert item(b, "M01", "sales2")["offer"] is None
        assert "proposal" not in item(b, "M05", "sales2")
        with desk.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            db = c.connection.driver_connection
            db.execute(plan(command.downgrade, "0010:0009"))
            assert desk.revision() is None and client.get("/api/v1/health/ready").status_code == 503
            with pytest.raises(psycopg.errors.RaiseException, match="held sourcing"):
                db.execute(plan(command.upgrade, "0009:0010"))
            db.execute("ROLLBACK")
            db.execute(plan(command.upgrade, "0009:0010", "restore=held"))
        assert desk.revision() == "0010"
        assert b.get("admissions", "operations/current", key).status_code == 404
        assert item(b, "M01", "sales2")["removed"]
        fresh = secrets.token_urlsafe(32)
        with desk.engine.begin() as c:
            local(c)
            c.execute(text("""INSERT INTO identity_decision
                (scope_id,rev,prev_rev,allowed,valid_from,actor_id,basis_ref,recorded_at)
                SELECT scope_id,3,2,true,clock_timestamp(),actor_id,basis_ref,clock_timestamp()
                FROM identity_decision WHERE scope_id=:id AND rev=2"""), {"id": scope_id})
            c.execute(text("UPDATE identity_scope SET current_rev=3 WHERE id=:id"), {"id": scope_id})
            account = c.scalar(text("""UPDATE web_session SET revoked_at=now() WHERE token_digest=:token
                RETURNING account_id"""), {"token": sha256(tokens["admissions"].encode()).hexdigest()})
            c.execute(text("""INSERT INTO web_session
                SELECT gen_random_uuid(),id,:digest,session_epoch,now(),now()+interval '1 hour',
                now()+interval '1 day',NULL FROM account WHERE id=:id"""),
                {"id": account, "digest": sha256(fresh.encode()).hexdigest()})
        assert b.get("admissions", "operations/current", key).status_code == 401
        new = Browser(client, dict(tokens, admissions=fresh))
        assert new.get("admissions", "operations/current", key).json()["operation_id"] == old["operation_id"]
        assert new.get("sales2", "operations/current", key).status_code == 404
        assert item(new, "M01")["net"] == 198000
        visible = item(new, "M01", "sales2")["offer"], "proposal" in item(new, "M05", "sales2")
        accept = new.post("sales2", url(one, "accept"), dict(reason(1), offer=old["resource_id"]), code=(200,409))
        approve = new.post("sales2", url(five, "approve"),
                           dict(reason(2), proposal=proposed["resource_id"]), code=(200,409))
        assert (visible, accept, approve) == ((None, False), 409, 409)
        retry = new.post("admissions", url(one, "offer"), reason(1))
        follow = new.post("admissions", url(five, "sources/propose"), change)
        new.post("sales2", url(one, "accept"), dict(reason(1), offer=retry["resource_id"]))
        new.post("sales2", url(five, "approve"), dict(reason(2), proposal=follow["resource_id"]))
        assert item(new, "M01", "sales2")["own"] and item(new, "M05")["source"] == "DY-B"
        assert item(new, "M01")["net"] == 198000
