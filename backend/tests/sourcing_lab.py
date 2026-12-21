"""UC01, UC04 and field-specific adoption, using isolated PG17 and session-bound desks."""

import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from app.desk import document
from app.materials import Permit, Scope, current, decide
from app.sourcing import Fact, Packet
from campaign_lab import asset, engine, insert, local, permit
from desk_lab import (
    BASE,
    BRIEF,
    ROOT,
    Browser,
    database,
    deployed,
    desk_db,
    file,
    login,
    materials,
    migrated,
    plan,
    proof,
    reporting,
    sample,
    search,
    serve,
    setup,
    vectors,
)
from sqlalchemy import text


@pytest.fixture(scope="module")
def source_db(desk_db):
    with desk_db.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
        db = c.connection.driver_connection
        sql = plan(command.upgrade, "0009:0010")
        with pytest.raises(psycopg.errors.DivisionByZero):
            db.execute(sql.replace("COMMIT;", "SELECT 1/0; COMMIT;"))
        db.execute("ROLLBACK")
        assert db.execute("SELECT to_regclass('p032_v1.source_vote')").fetchone() == (None,)
        db.execute(sql)
        assert db.execute("""SELECT count(*),bool_and(convalidated) FROM pg_constraint
            WHERE connamespace='p032_v1'::regnamespace AND contype='f'""").fetchone() == (232, True)
    return desk_db


def prepare(c, desk, tokens, d):
    local(c)
    audience = uuid4()
    insert(c, "INSERT INTO applicability VALUES(:a,:org,'public',gen_random_uuid())", d, a=audience)
    catalog = {}
    slots = {}
    fact = Fact(
        "连续矩形卷积",
        "两个矩形等宽时为三角形",
        "从零开始、高度为一、连续时间、宽度为正",
        "宽 1 与 3 时，平顶从 1 到 3",
        "y(t)=max(0,min(t,a)-max(0,t-b))",
    )

    # Synthetic page 5 has an explicit 600 x 420 coordinate frame, independent of viewport size.
    page = [d["page"]]
    for part, box in (("formula", [32, 96, 536, 72]), ("figure", [32, 184, 536, 204])):
        loc = uuid4()
        region = document(
            c, desk, loc, "source_region", 1,
            {"version": str(d["version"]), "page": 5, "part": part, "box": box}, module="04",
        )
        insert(
            c, """INSERT INTO location(id,asset_version_id,loc_no,kind,page_no,region_ref)
                  VALUES(:id,:version,:n,'page',5,:region_id)""",
            d, id=loc, n=len(page)+1, region_id=region,
        )
        page.append(loc)

    def packet(version, title, basis, flags=(), offset=0):
        if version in catalog:
            return catalog[version]
        _, processing = permit(c, d, version, "processing")
        scope = Scope(d["org"], version, "admissions", audience)
        scope_id = uuid4()
        insert(
            c,
            "INSERT INTO permit_scope VALUES(:s,:v,'admissions',:a,NULL)",
            d,
            s=scope_id,
            v=version,
            a=audience,
        )
        digest = c.scalar(text("SELECT digest FROM asset_version WHERE id=:v"), {"v": version})
        card = Packet(
            title, scope, Permit(scope_id, 1), d["audience"], processing, digest, basis, flags, fact, offset
        )
        catalog[version] = card
        return card

    for label, slot in desk.slots.items():
        if slot.scope.version == d["version"]:
            slot = replace(slot, releases={key: replace(v, locations=tuple(page)) for key, v in slot.releases.items()})
        first = next(iter(slot.releases.values()))
        name = next((key for key in ("V-01", "V-02") if key in first.label), first.label.split(" · ")[0])
        card = packet(
            slot.scope.version,
            name + "整理版",
            "独立的整版公开依据，合成演练",
            offset={"V-01": 2500000, "V-02": 480000}.get(name, 0),
        )
        slots[label] = replace(slot, scope=card.scope, permit=card.target, packet=card)
    for name, flags, basis in (
        ("原课", ("未准原声", "未准浮层"), "仅画面有依据"),
        ("仅加工", (), None),
        ("沿用母版的派生件", (), None),
    ):
        version = asset(c, d, 7200, name)
        insert(
            c,
            """INSERT INTO location(id,asset_version_id,loc_no,kind,track_no,start_ms,end_ms)
            VALUES(gen_random_uuid(),:v,1,'media',1,2500000,2519000)""",
            d,
            v=version,
        )
        packet(version, name, basis, flags)
    targets = frozenset(catalog)
    assignments = dict(desk.assignments)
    for key in ("teacher", "manager", "alternate"):
        account, role, tokens[key] = login(c, d, same=key in ("teacher", "alternate"))
        assignments[account] = (role, "manager" if key == "alternate" else key, targets)
    return replace(desk, slots=slots, assignments=assignments, sources=catalog), tokens, d


@pytest.fixture
def room(source_db, setup):
    with source_db.begin() as c:
        return prepare(c, *setup)


def card(b, role, match):
    response = b.get(role)
    assert response.status_code == 200, ("source listing", response.status_code)
    data = response.json()
    b.csrf[role] = data["csrf"]
    return next(v for v in data["sources"] if match in v["title"])


def sign(b, role, match, accept=True, code=200, key=None):
    item = card(b, role, match)
    lane = "facts" if role == "teacher" else "file"
    body = {
        "expected_revision": item[lane]["seq"],
        "packet": item["digest"],
        "accepted": accept,
        "reason": "整份文件和独立凭据已核" if lane == "file" else "条件和反例已复算",
    }
    return b.post(role, "sources/" + item["version"] + "/" + lane, body, key, code)


def release(b, name):
    sign(b, "manager", name)
    sign(b, "teacher", name)


def brief(b, label="XHS-A", mode="independent", attachments=None, **extra):
    row = b.read(slot=label)
    body = dict(BRIEF, slot=label, mode=mode, source=row["source"]["version"], action="私信提交画图卡点")
    if attachments is not None:
        body["attachments"] = attachments
    return b.post("editor", "briefs", body, **extra)


def draft(b, label):
    w = b.read(slot=label)
    path = "works/" + w["work"] + "/"
    b.post(
        "editor",
        path + "drafts",
        {"expected_revision": w["revision"], "channel": w["channel"], "draft": None, "patch": w["initial"]},
    )
    return path, b.read(slot=label)


def test_separate_approvals(room):
    desk, tokens, _d = room
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        assert client.get(BASE + "health/ready").json()["revision"] == "0010"
        assert b.read()["state"] == "blocked"
        label = "讲义"
        item = card(b, "teacher", label)
        assert item["locations"][0]["page"] == 5 and item["fact"]["counterexample"].startswith("宽 1")
        b.post(
            "editor",
            "sources/" + item["version"] + "/facts",
            {"expected_revision": 0, "packet": item["digest"], "reason": "越权", "accepted": True},
            code=404,
        )
        sign(b, "teacher", label, False)
        key = str(uuid4())
        r = sign(b, "teacher", label, key=key)
        assert r["revision"] == 2
        sign(b, "alternate", label, code=409)
        assert card(b, "manager", label)["file"]["seq"] == 0
        assert b.read()["state"] == "blocked"
        sign(b, "manager", label)
        assert b.get("teacher", "operations/current", key).json()["resource_id"] == r["resource_id"]
        assert b.get("alternate", "operations/current", key).status_code == 404
        assert b.read()["state"] == "new"
        for name in ("原课", "仅加工", "沿用母版"):
            sign(b, "teacher", name)
            sign(b, "manager", name, code=409)
            sign(b, "manager", name, False)
        assert card(b, "manager", "原课")["flags"] == ["未准原声", "未准浮层"]
        assert "V-01" not in b.get("editor").text
        release(b, "V-01")
        brief(b, "DY-B")
        assert min(x["original"][0] for x in b.read(slot="DY-B")["source"]["locations"]) == 2500000
        with desk.engine.begin() as c:
            for packet in desk.sources.values():
                assert (current(c, packet.scope) == packet.target) == ("整理版" in packet.title)
    print(
        "AC03 returns and two signatures, alias and raw/processing/derived blocked, independent release allowed"
    )


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
def test_source_boundaries(room):
    desk, tokens, _d = room
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        release(b, "讲义")
        release(b, "V-01")
        source = b.read()["source"]
        ver = source["version"]
        b.post("editor", "briefs", BRIEF, code=409)
        brief(b, mode="topic", attachments=[ver], code=409)
        brief(b, mode="attachments", attachments=[b.read(slot="DY-B")["source"]["version"]], code=409)
        receipt = brief(b, mode="attachments", attachments=[])
        w = b.read()
        assert w["state"] == "needs_input" and w["brief"]["missing"] == ["授权讲义整理版 · 第 5 页卷积配图"]
        assert not w.get("initial") and not w.get("releases") and "fact" not in w["source"]
        path = "works/" + w["work"] + "/"
        b.post(
            "editor",
            path + "drafts",
            {"expected_revision": 1, "channel": "XHS", "draft": None, "patch": {"title": "绕过"}},
            code=409,
        )
        patch = {
            "expected_revision": 1,
            "channel": "XHS",
            "brief": receipt["resource_id"],
            "manual": "中断后先列三步人工提纲",
            "attachments": [],
        }
        saved = b.post("editor", path + "supplements", patch)
        assert b.read()["brief"]["manual"] == patch["manual"]
        patch.update(attachments=[ver])
        b.post("editor", path + "supplements", patch, code=409)
        patch.update(expected_revision=2, brief=saved["resource_id"])
        b.post("editor", path + "supplements", patch)
        _, row = draft(b, "XHS-A")
        assert row["revision"] == 3 and row["brief"]["mode"] == "attachments" and not row["brief"]["missing"]
        assert all(row["brief"][key] == BRIEF[key] for key in ("audience", "stage", "question", "goal"))
        assert row["brief"]["action"] == "私信提交画图卡点" and row["channel"] == "XHS"
        for mode, label in [("independent", "XHS-B"), ("topic", "WX-A")]:
            brief(b, label, mode)
            row = b.read(slot=label)
            assert (
                row["brief"]["mode"] == mode
                and row["brief"]["action"]
                and row["channel"] == label.split("-")[0]
            )
            assert row["brief"]["sources"] == [ver] and row["source"]["fact"]["formula"].startswith("y(t)")
            assert all(row["brief"][key] == BRIEF[key] for key in ("audience", "stage", "question", "goal"))
            assert row["brief"]["action"] == "私信提交画图卡点"
        with desk.engine.begin() as c:
            local(c)
            assert (
                c.scalar(
                    text("SELECT count(*) FROM version_ref WHERE object_id=:w AND kind='brief'"),
                    {"w": desk.slots["XHS-A"].work},
                )
                == 3
            )
    print("AC02 three scopes, missing figure, manual continuity, stale revision and original supplement")


def test_alias_race_and_held_tables(room):
    desk, tokens, _d = room
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        with ThreadPoolExecutor(2) as pool:
            assert sorted(
                pool.map(lambda role: sign(b, role, "讲义", code=(200, 409)), ["teacher", "alternate"])
            ) == [200, 409]
        assert not card(b, "teacher", "讲义")["active"]
        marker = "SELECT tableoid,id FROM p032_v1.source_vote ORDER BY id"
        with desk.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            db = c.connection.driver_connection
            initial = db.execute(marker).fetchall()
            db.execute(plan(command.downgrade, "0010:0009"))
            assert client.get(BASE + "health/ready").status_code == 503
            with pytest.raises(psycopg.errors.RaiseException, match="held sourcing"):
                db.execute(plan(command.upgrade, "0009:0010"))
            db.execute("ROLLBACK")
            db.execute(plan(command.upgrade, "0009:0010", "restore=held"))
            assert initial == db.execute(marker).fetchall()
        assert client.get(BASE + "health/ready").status_code == 200
        p = desk.slots["DY-B"].packet
        with desk.engine.begin() as c:
            local(c)
            c.execute(
                text(
                    "ALTER TABLE service_result ADD CONSTRAINT inject_vote_failure CHECK (action<>'file') NOT VALID"
                )
            )
        k = str(uuid4())
        try:
            sign(b, "manager", "V-01", key=k, code=409)
            assert b.get("manager", "operations/current", k).status_code == 404
            with desk.engine.begin() as c:
                assert current(c, p.scope) is None
        finally:
            with desk.engine.begin() as c:
                c.execute(text("ALTER TABLE p032_v1.service_result DROP CONSTRAINT inject_vote_failure"))
        assert not sign(b, "manager", "V-01", key=k)["replayed"]
    print("0010, 232 FK, race, held roundtrip, final receipt abort, permit and signature rolled back")


def edit_payload(w):
    return {"channel": w["channel"], "expected_revision": w["revision"], "draft": w["draft"]}


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
def test_five_channel_assessment(room):
    desk, tokens, _d = room
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        for source in ("讲义", "V-01", "V-02"):
            release(b, source)
        rows = {}
        for label in desk.slots:
            brief(b, label)
            path, w = draft(b, label)
            if label == "DY-B":
                assert w["assessment"]["issues"][0]["code"] == "condition"
                b.post("editor", path + "drafts", dict(edit_payload(w), patch={"release": "DY-B"}))
                w = b.read(slot=label)
            rows[label] = w
            assert not w["assessment"]["issues"], (label, w["assessment"])
            assert w["assessment"]["opening"] and w["assessment"]["angle"]
            assert w["assessment"]["source"] == w["brief"]["source"]
            b.post("editor", path + "suggestions", edit_payload(w))
        assert len({w["assessment"]["angle"] for w in rows.values()}) == 10
        w = rows["XHS-B"]
        path = "works/" + w["work"] + "/"
        w1 = rows["XHS-A"]
        b.post(
            "editor",
            path + "drafts",
            dict(
                edit_payload(w),
                patch={
                    "title": "只换标题",
                    "copy": w1["content"]["copy"],
                    "action": "我的真实学员亲测提分 40 分",
                },
            ),
        )
        w = b.read(slot="XHS-B")
        issues = w["assessment"]["issues"]
        assert {(i["code"], i["field"]) for i in issues} == {("duplicate", "copy"), ("testimonial", "action")}
        assert all(i["location"] and i["advice"] for i in issues)
        b.post("editor", path + "submissions", edit_payload(w))
        from desk_lab import payload

        w = b.read("reviewer", "XHS-B")
        review = dict(payload(w), position="正文", reason="换标题和见证")
        b.post("reviewer", path + "reviews", dict(review, accepted=True), code=409)
        b.post("reviewer", path + "reviews", dict(review, accepted=False))
        assert b.read(slot="XHS-B")["state"] == "returned"
    print("AC04 five channels, ten distinct openings, title-only and unverifiable endorsement rejected")


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
def test_version_bound_suggestions(room):
    desk, tokens, d = room
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        release(b, "V-02")
        brief(b, "DY-A")
        path, w = draft(b, "DY-A")
        post = edit_payload(w)
        key = str(uuid4())
        uid = b.post("editor", path + "suggestions", post, key)["resource_id"]
        assert b.post("editor", path + "suggestions", post, key)["replayed"]
        assert "fields" not in b.read(slot="DY-A")["suggestion"]
        offer = b.get("editor", path + "suggestions/" + uid).json()
        assert b.get("reviewer", path + "suggestions/" + uid).status_code == 404
        assert offer["id"] == uid and offer["editable"] and "title" in offer["fields"]
        patch = dict(post, suggestion=uid, fields=["subtitle"])
        b.post("editor", path + "adoptions", dict(patch, fields=["subtitle", "subtitle"]), code=409)
        b.post("editor", path + "adoptions", dict(patch, fields=["release"]), code=422)
        brief(b, "BL-A")
        other, o = draft(b, "BL-A")
        b.post(
            "editor",
            other + "adoptions",
            dict(edit_payload(o), suggestion=uid, fields=["subtitle"]),
            code=409,
        )
        with ThreadPoolExecutor(2) as pool:
            assert sorted(
                pool.map(lambda _: b.post("editor", path + "adoptions", patch, code=(200, 409)), range(2))
            ) == [200, 409]
        new = b.read(slot="DY-A")
        assert not new["suggestion"]["editable"]
        assert new["content"] == dict(w["content"], subtitle=offer["fields"]["subtitle"])
        assert new["content"] != w["content"]
        assert new["revision"] == 2 and new["adopted"] == ["subtitle"]
        b.post("editor", path + "submissions", edit_payload(new), code=409)
        b.post("editor", path + "adoptions", dict(patch, expected_revision=2, draft=new["draft"]), code=409)
        uid2 = b.post("editor", path + "suggestions", edit_payload(new))["resource_id"]
        b.post("editor", path + "drafts", dict(edit_payload(new), patch={"title": "先猜图形，再检查"}))
        b.post(
            "editor", path + "adoptions", dict(edit_payload(new), suggestion=uid2, fields=["title"]), code=409
        )
        with desk.engine.begin() as c:
            local(c)
            uses = c.scalar(
                text("""SELECT count(*) FROM use_target t JOIN actual_use a ON t.id=a.target_id
                                 WHERE t.draft_version_id=:draft"""),
                {"draft": new["draft"]},
            )
            assert uses == len(w["source"]["locations"])
            p = desk.slots["DY-A"].packet
            decide(
                c,
                p.scope,
                expected=1,
                allow=False,
                person=d["person"],
                reason=proof(c, d, "permit_reason", p.target.scope),
                scan=proof(c, d, "suspension_scan", p.target.scope),
            )
        assert b.get("editor", path + "suggestions/" + uid2).status_code == 404
        assert (
            "suggestion" not in b.read(slot="DY-A")
            and b.get("editor", "operations/current", key).status_code == 404
        )
        with desk.engine.begin() as c:
            local(c)
            decide(
                c,
                p.scope,
                expected=2,
                allow=True,
                person=d["person"],
                reason=proof(c, d, "permit_reason", p.target.scope),
            )
        assert b.read(slot="DY-A")["state"] == "blocked"
    print(
        "AC05 same work, exact draft, subtitle-only concurrency, cross-work and stale response, regrant denied"
    )


def scenario(client, tokens, channel, name, roles):
    env = {**os.environ, "LAB_ORIGIN": str(client.base_url).rstrip("/"), "LAB_CHANNEL": channel}
    env.update({"LAB_" + name.upper(): tokens[name] for name in roles})
    if os.environ.get("APP858_COURSE_RUN"):
        shots = ROOT / ".local" / "sourcing-qa"
        shots.mkdir(exist_ok=True)
        env["LAB_SHOTS"] = str(shots)
    subprocess.run(["node", "tests/" + name + "-lab.mjs"], cwd=ROOT / "web", env=env, timeout=135, check=True)


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
@pytest.mark.parametrize("channel", ["chrome", "msedge"])
def test_sourcing_browser(room, channel):
    desk, tokens, _d = room
    with serve(desk=desk) as client:
        scenario(client, tokens, channel, "sourcing", ["teacher", "manager", "editor"])


def test_offline_failure_and_no_expansion(room, monkeypatch):
    from app import editorial

    desk, tokens, _ = room
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        release(b, "讲义")
        brief(b, mode="attachments", attachments=[b.read()["source"]["version"]])
        path, w = draft(b, "XHS-A")
        calls = []

        def broken(*args):
            calls.append(True)
            raise TimeoutError()

        monkeypatch.setattr(editorial, "fields", broken)
        k = str(uuid4())
        cmd = edit_payload(w)
        response = b.post("editor", path + "suggestions", cmd, k)
        assert response["state"] == "manual" and b.post("editor", path + "suggestions", cmd, k)["replayed"]
        assert calls == [True] and not b.read()["suggestion"]
        b.post(
            "editor",
            path + "drafts",
            dict(cmd, patch={"title": "人工续写，先检验等宽条件", "action": "核第 8 页"}),
        )
        fresh = b.read()
        assert fresh["revision"] == 2 and fresh["brief"] == w["brief"]
        assert fresh["assessment"]["issues"][0]["code"] == "citation"
        slot = desk.slots["XHS-A"]
        with pytest.raises(ValueError, match="source binding"):
            replace(desk, slots={"XHS-A": replace(slot, packet=None)})
    print("AC02 interrupted offline suggestion, exact retry retained, manual continuation and bad citation")

@pytest.mark.parametrize("setup", ["batch"], indirect=True)
def test_page_formula_figure_and_timeline_anchors(room):
    from app import sourcing
    from app.impact import InvalidRecord

    desk, tokens, d = room
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        release(b, "讲义")
        brief(b)
        _, result = draft(b, "XHS-A")
        source = result["source"]
        locations = source["locations"]
        assert [p.get("part", "page") for p in locations] == ["page", "formula", "figure"]
        assert {p["page"] for p in locations} == {5} and len({p["region"] for p in locations}) == 3
        assert locations[1]["box"] == [32, 96, 536, 72] and locations[2]["box"] == [32, 184, 536, 204]
        assert result["assessment"]["locations"] == [p["id"] for p in locations]
        assert source["version"] == str(d["version"]) and source["fact"]["formula"].startswith("y(t)=")
        for label, name, start in [("DY-B", "V-01", 2500000), ("DY-A", "V-02", 480000)]:
            release(b, name)
            brief(b, label)
            video = b.read(slot=label)["source"]
            assert video["version"] != source["version"]
            for loc in video["locations"]:
                assert loc["track"] == 1 and loc["original"] == [start + x for x in loc["span"]]
                assert loc["span"][0] < loc["span"][1]
        with desk.engine.begin() as c:
            local(c)
            p = desk.slots["XHS-A"].packet
            # Mutating a location or its stored body must not silently rebind signed references.
            for sql in [
                "UPDATE location SET page_no=6 WHERE id=:loc",
                "UPDATE location SET region_ref=:sub WHERE id=:loc",
                "UPDATE desk_document SET body=jsonb_set(body,'{part}','\"figure\"') WHERE version_id=:ref",
            ]:
                savepoint = c.begin_nested()
                c.execute(text(sql), {"loc": locations[1]["id"], "ref": locations[1]["region"],
                                       "sub": locations[2]["region"]})
                with pytest.raises(InvalidRecord):
                    sourcing.packet_body(c, p)
                savepoint.rollback()
            assert sourcing.active(c, p)


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
def test_catalog_loads_each_shared_packet_once_per_request(room):
    from collections import Counter
    from sqlalchemy import event

    desk, tokens, _ = room
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        for name in ("讲义", "V-01", "V-02"):
            release(b, name)
        for label in desk.slots:
            brief(b, label)
            draft(b, label)
        counts = Counter()

        def count(_, cursor, sql, *args):
            counts["all"] += 1
            if "v.digest,v.duration_ms,v.page_count" in sql:
                counts["packets"] += 1
            if "FROM source_vote s" in sql:
                counts["votes"] += 1

        event.listen(desk.engine, "before_cursor_execute", count)
        try:
            for _ in range(2):
                counts.clear()
                response = b.get("editor")
                assert response.status_code == 200
                entries = response.json()["items"]
                assert len(entries) == 10 and all(i.get("draft") for i in entries)
                print("catalog query profile", dict(counts))
                assert counts["packets"] == counts["votes"] == 3
        finally:
            event.remove(desk.engine, "before_cursor_execute", count)


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
def test_catalog_rechecks_deadline_before_returning_any_fields(room, monkeypatch):
    from app import desk as flow

    desk, tokens, _ = room
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        for name, label in (("讲义","XHS-A"), ("V-01","DY-B")):
            release(b, name)
            brief(b, label)
            draft(b, label)
        scope = desk.slots["XHS-A"].permit.scope
        with desk.engine.begin() as c:
            due = c.scalar(text("""UPDATE p032_v1.permit_decision
                SET valid_until=clock_timestamp()+interval '2 seconds' WHERE scope_id=:scope AND rev=1
                RETURNING valid_until"""), {"scope":scope})
        original = flow.snapshot
        reached = []

        def delayed(c, room, slot, **kwargs):
            row = original(c, room, slot, **kwargs)
            if slot.work == desk.slots["XHS-A"].work:
                assert row.get("draft")
                reached.append(True)
                c.execute(text("SELECT pg_sleep(greatest(0,extract(epoch FROM (:due-clock_timestamp()))))"),
                          {"due":due})
            return row

        with monkeypatch.context() as hook:
            hook.setattr(flow, "snapshot", delayed)
            result = b.get("editor")
        assert reached and result.status_code == 200
        entries = {i["label"]:i for i in result.json()["items"]}
        assert entries["DY-B"]["content"]
        for label, slot in desk.slots.items():
            if slot.permit.scope == scope:
                assert entries[label] == {"label":label, "work":str(slot.work), "state":"blocked", "revision":0}
        assert b.read()["state"] == "blocked"


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
@pytest.mark.parametrize("read", ["fields", "progress", "receipt"])
def test_expiry_during_offer_blocks_related_reads(room, monkeypatch, read):
    from app import desk as flow
    from app import editorial

    desk, tokens, _ = room
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        release(b, "讲义")
        brief(b)
        path, w = draft(b, "XHS-A")
        key = str(uuid4())
        result = b.post("editor", path + "suggestions", edit_payload(w), key)
        endpoint = {
            "fields": path + "suggestions/" + result["resource_id"],
            "progress": "tasks/" + w["work"] + "/progress",
            "receipt": "operations/current",
        }[read]
        assert b.get("editor", endpoint, key).status_code == 200
        owner, method = (flow, "snapshot") if read == "receipt" else (editorial, "offer")
        real = getattr(owner, method)
        seen = []

        def across_deadline(c, *args, **kwargs):
            item = real(c, *args, **kwargs)
            assert item and (read == "receipt" or str(item["id"]) == result["resource_id"])
            seen.append(True)
            # Advance across a real database deadline while this transaction holds the scope lock.
            c.execute(text("""UPDATE permit_decision SET valid_until=clock_timestamp()+interval '100 ms'
                WHERE scope_id=:scope AND rev=1"""), {"scope": desk.slots["XHS-A"].permit.scope})
            c.execute(text("SELECT pg_sleep(0.15)"))
            return item

        with monkeypatch.context() as hook:
            hook.setattr(owner, method, across_deadline)
            res = b.get("editor", endpoint, key)
        assert seen == [True]
        assert res.status_code == 404 and result["resource_id"] not in res.text


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
@pytest.mark.parametrize("flag", ["未准原声", "未准浮层"])
def test_one_uncleared_component_blocks_the_whole_file(room, flag):
    desk, tokens, _ = room
    packet = next(p for p in desk.sources.values() if p.title == "原课")
    sources = {**desk.sources, packet.scope.version: replace(packet, flags=(flag,))}
    with serve(desk=replace(desk, sources=sources)) as client:
        b = Browser(client, tokens)
        sign(b, "teacher", "原课")
        sign(b, "manager", "原课", code=409)
        row = card(b, "manager", "原课")
        assert row["flags"] == [flag] and row["file"]["seq"] == 0 and not row["active"]
        with desk.engine.begin() as c:
            assert current(c, packet.scope) is None
            assert current(c, packet.internal()) == packet.processing
