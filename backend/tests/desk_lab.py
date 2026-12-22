"""P07 two-work desk, four session roles and offline channel. Disposable PG17 only."""

import os
import secrets
import subprocess
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from app import campaign, course_jobs
from app.course import vtt
from app.desk import Desk, Intake, MediaNotice, Release, Slot
from app.snapshots import COOKIE
from campaign_lab import (
    TIME,
    actor,
    asset,
    cases,
    engine,
    insert,
    local,
    make_job,
    media_inputs,
    permit,
    summary,
)
from impact_lab import deployed, proof
from material_lab import change, file, materials
from postgres_lab import migrated, plan, sample
from report_lab import reporting, serve
from retrieval_lab import search
from sqlalchemy import text
from tests.course_gallery import ARTICLES
from tests.course_lab import CUTS
from tests.course_sources import ROOT
from tests.course_windows import COURSES
from vector_lab import database, vectors


@pytest.fixture(scope="module")
def desk_db(engine):
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
        db = c.connection.driver_connection
        up = plan(command.upgrade, "0008:0009")
        with pytest.raises(psycopg.errors.DivisionByZero):
            db.execute(up.replace("COMMIT;", "SELECT 1/0; COMMIT;"))
        db.execute("ROLLBACK")
        assert db.execute("SELECT to_regclass('p032_v1.desk_document')").fetchone() == (None,)
        db.execute(up)
        assert db.execute("""SELECT count(*),bool_and(convalidated) FROM pg_constraint
            WHERE connamespace='p032_v1'::regnamespace AND contype='f'""").fetchone() == (219, True)
    return engine


def login(c, d, *, same=False):
    token = secrets.token_urlsafe(32)
    args = dict(
        d,
        person=d["person"] if same else uuid4(),
        account=uuid4(),
        role_key=uuid4(),
        digest=sha256(token.encode()).hexdigest(),
    )
    if not same:
        insert(c, "INSERT INTO person VALUES(:person,:org,gen_random_uuid())", args)
        insert(
            c,
            "INSERT INTO identity_scope VALUES(gen_random_uuid(),'member',:person,NULL,:group_key,NULL)",
            args,
        )
    for sql in [
        "INSERT INTO account VALUES(:account,:org,:person,1)",
        """INSERT INTO web_session VALUES(gen_random_uuid(),:account,:digest,1,now(),
            now()+interval '1 hour',now()+interval '1 day',NULL)""",
        """INSERT INTO identity_scope(id,kind,person_id,account_id,scope_key) VALUES
            (gen_random_uuid(),'account',:person,:account,:account),
            (gen_random_uuid(),'role',:person,:account,:role_key)""",
        """INSERT INTO identity_decision(scope_id,rev,allowed,valid_from,actor_id,basis_ref,recorded_at)
            SELECT id,1,true,now(),:person,:permission,now()
            FROM identity_scope WHERE person_id=:person AND current_rev IS NULL""",
        "UPDATE identity_scope SET current_rev=1 WHERE person_id=:person AND current_rev IS NULL",
    ]:
        insert(c, sql, args)
    return args["account"], args["role_key"], token


def trial(c, d, video, aspect=None):
    recipe = uuid4()
    insert(
        c,
        """INSERT INTO version_ref VALUES
        (:id,:org,'02','template',gen_random_uuid(),1,:source,gen_random_uuid(),'lab',now())""",
        d,
        id=recipe,
    )
    ref, accepted = campaign.trial(
        c,
        actor(d, "editor", [recipe]),
        recipe,
        d["inventory"],
        "video" if video else "text",
        aspect or ("9:16" if video else "3:4"),
        approved=True,
        regions=[(10, 10, 300, 130)],
        viewport=(0, 0, 640, 360) if aspect == "16:9" else ((0, 0, 360, 640) if video else (0, 0, 600, 800)),
    )
    assert accepted
    return ref


def track(run, key, item):
    # Regenerate from the fixed course clock, then compare both the manifest and VTT sidecar.
    if key == "DY-B-r1":
        cues = []
    else:
        a, b = {"DY-B": (1000, 11000), "BL-B": (1000, 22000), "DY-A": (2000, 9000), "BL-A": (2000, 14000)}[
            key
        ]
        cues = [
            [a, a + 3840, "这两个矩形必须等宽，结果才是三角形。"],
            [b, b + 4080, "这幅图仅作示意，请保留完整的横轴。"],
        ]
    if run:
        assert item["voice"] == cues
        assert (ROOT / ".local" / run / (key + ".vtt")).read_text("utf8") == vtt(cues)
    return vtt(cues).strip() if cues else None


@pytest.fixture
def setup(desk_db, sample, file, request):
    return seed_desk(desk_db, sample, file, batch=getattr(request, "param", None) == "batch")


def seed_desk(desk_db, sample, file, *, batch):
    task, d, token = sample
    scope, _ = file
    items = media_inputs()
    run = os.environ.get("APP858_COURSE_RUN")
    with desk_db.begin() as c:
        local(c)
        (case,) = cases(c, d, 1)
        text_auth = change(c, scope, d)
        video, auth = permit(c, d, asset(c, d, 70, items["DY-B"]["edition"]), "admissions")
        videos = {}
        for i, key in enumerate(("DY-B-r1", "DY-B")):
            item = items[key]
            out = asset(c, d, item["duration"], item["digest"])
            locs = []
            for n, (a, b) in enumerate(CUTS[key][1], 1):
                loc = uuid4()
                insert(
                    c,
                    """INSERT INTO location(id,asset_version_id,loc_no,kind,track_no,start_ms,end_ms)
                    VALUES(:loc,:v,:n,'media',1,:a,:b)""",
                    d,
                    loc=loc,
                    v=video.version,
                    n=i * 100 + n,
                    a=(a - 2500) * 1000,
                    b=(b - 2500) * 1000,
                )
                locs.append(loc)
            content = (ROOT / ".local" / run / (key + ".mp4")).read_bytes() if run else None
            videos[key] = Release(
                tuple(locs),
                ("补全等宽条件" if i else "缺少等宽条件")
                + f" · {item['duration']} 秒 · V-01 "
                + "、".join(f"{a}–{b}s" for a, b in CUTS[key][1]),
                out,
                item["digest"],
                content,
                bool(i),
                subtitle=track(run, key, item),
                duration_ms=item["duration"] * 1000,
            )

        def article(key):
            _, title, pages = ARTICLES[key]
            pictures = tuple((a, b) for _, _, a, b in pages)
            action = {
                "XHS": "私信说明你的卷积画图卡点",
                "WX": "回复你的复习计划",
                "ZH": "写出反例，说明适用条件",
            }[key.split("-")[0]]
            release = Release((d["page"],), "授权讲义 · 第 5 页", charts=pictures, aspect="3:4")
            return Slot(
                uuid4(),
                scope,
                text_auth,
                trial(c, d, False),
                {"p5": release},
                {
                    "title": title,
                    "copy": "\n\n".join(h + "\n" + p for h, p, *_ in pages),
                    "action": action,
                    "release": "p5",
                },
            )

        xhs = article("XHS-A")
        dy = Slot(
            uuid4(),
            video,
            auth,
            trial(c, d, True),
            videos,
            {
                "title": CUTS["DY-B"][2],
                "copy": "矩形脉冲卷积，先比较宽度再连线。",
                "action": CUTS["DY-B"][3],
                "release": "DY-B-r1",
            },
        )
        slots = {"XHS-A": xhs, "DY-B": dy}
        if batch:
            for key in ARTICLES:
                if key != "XHS-A":
                    slots[key] = article(key)
            second = permit(c, d, asset(c, d, 60, items["BL-A"]["edition"]), "admissions")
            for idx, key in enumerate(("DY-A", "BL-A", "BL-B"), 10):
                item = items[key]
                name, bounds, title, action = CUTS[key]
                src, allowed = (video, auth) if name == "V-01" else second
                offset = 2500 if name == "V-01" else 480
                aspect = "16:9" if key.startswith("BL") else "9:16"
                locs = []
                for n, (a, b) in enumerate(bounds, 1):
                    loc = uuid4()
                    insert(
                        c,
                        """INSERT INTO location(id,asset_version_id,loc_no,kind,track_no,start_ms,end_ms)
                        VALUES(:loc,:v,:n,'media',1,:a,:b)""",
                        d,
                        loc=loc,
                        v=src.version,
                        n=idx * 100 + n,
                        a=(a - offset) * 1000,
                        b=(b - offset) * 1000,
                    )
                    locs.append(loc)
                content = (ROOT / ".local" / run / (key + ".mp4")).read_bytes() if run else None
                out = asset(c, d, item["duration"], item["digest"])
                release = Release(
                    tuple(locs),
                    f"{name} · {item['duration']} 秒 · " + "、".join(f"{a}–{b}s" for a, b in bounds),
                    out,
                    item["digest"],
                    content,
                    aspect=aspect,
                    subtitle=track(run, key, item),
                    duration_ms=item["duration"] * 1000,
                )
                slots[key] = Slot(
                    uuid4(),
                    src,
                    allowed,
                    trial(c, d, True, aspect),
                    {key: release},
                    {
                        "title": title,
                        "copy": {
                            "DY-A": "先猜图形，再对照宽度。",
                            "BL-A": "暂停推导，对照交集长度。",
                            "BL-B": "从翻转到求交，检查平顶的两个端点。",
                        }[key],
                        "action": action,
                        "release": key,
                        "subtitle": release.subtitle,
                    },
                    ("undated", "wrong_edition", "match") if key == "BL-B" else ("match",),
                )
        works = frozenset(s.work for s in slots.values())
        notices = ()
        editor_role = d["role_key"]
        if batch:
            job = make_job(c, task, d, 2700, checksum=COURSES["V-02"])
            step = course_jobs.start(c, job, d["recovery"], 1)
            assert course_jobs.record(c, job, d["recovery"], step, "failed", "simulated-failure")
            notices = (MediaNotice("V-02", job, d["recovery"]),) * 2
            # The original role remains pinned to the transcription delegation.
            # The same account also holds a separate editor role.
            editor_role = uuid4()
            role_id = uuid4()
            insert(
                c,
                """INSERT INTO identity_scope(id,kind,person_id,account_id,scope_key)
                VALUES(:id,'role',:person,:account,:key)""",
                d,
                id=role_id,
                key=editor_role,
            )
            insert(
                c,
                """INSERT INTO identity_decision(scope_id,rev,allowed,valid_from,actor_id,basis_ref,recorded_at)
                VALUES(:id,1,true,now(),:person,:permission,now())""",
                d,
                id=role_id,
            )
            insert(c, "UPDATE identity_scope SET current_rev=1 WHERE id=:id", d, id=role_id)
        assignments = {d["account"]: (editor_role, "editor", works)}
        tokens = {"editor": token}
        for key in ("reviewer", "other", "alias", "admissions", "cashier", "limited"):
            account, role, tokens[key] = login(c, d, same=key == "alias")
            duty = "reviewer" if key in ("other", "alias", "limited") else key
            targets = frozenset([case]) if duty in ("admissions", "cashier") else works
            assignments[account] = (role, duty, frozenset([xhs.work]) if key == "limited" else targets)
        info = Intake(case, d["issuer"], xhs.work, {"P01": (50000, TIME), "P02": (148000, TIME)})
        desk = Desk(
            desk_db,
            d["org"],
            d["group_key"],
            d["inventory"],
            d["env"],
            assignments,
            slots,
            info,
            notices=notices,
        )
    return desk, tokens, d


BASE = "/api/v1/"
BRIEF = {
    "slot": "XHS-A",
    "expected_revision": 0,
    "audience": "858 考生",
    "stage": "强化",
    "question": "什么时候有平顶？",
    "goal": "预约答疑",
}


class Browser:
    def __init__(self, client, tokens):
        self.client = client
        self.tokens = tokens
        self.csrf = {}

    def get(self, role, path="works", key=None):
        headers = {"cookie": COOKIE + "=" + self.tokens[role]}
        if key:
            headers["Idempotency-Key"] = key
        return self.client.get(BASE + path, headers=headers)

    def read(self, role="editor", slot="XHS-A"):
        data = self.get(role).json()
        self.csrf[role] = data["csrf"]
        return next((w for w in data["items"] if w["label"] == slot), data.get("intake"))

    def post(self, role, path, body, key=None, code=200, **extra):
        if role not in self.csrf:
            self.read(role)
        headers = {
            "cookie": COOKIE + "=" + self.tokens[role],
            "origin": str(self.client.base_url).rstrip("/"),
            "X-CSRF-Token": self.csrf[role],
            "Idempotency-Key": key or str(uuid4()),
            **extra,
        }
        response = self.client.post(BASE + path, headers=headers, json=body)
        if isinstance(code, tuple):
            assert response.status_code in code
            return response.status_code
        assert response.status_code == code, (path, response.status_code, code)
        return response.json()


def payload(row):
    return {k: row[k] for k in ("channel", "submission", "edition")} | {"expected_revision": row["revision"]}


def start(browser, slot="XHS-A"):
    browser.post("editor", "briefs", dict(BRIEF, slot=slot))
    w = browser.read(slot=slot)
    path = "works/" + w["work"] + "/"
    draft = {"channel": w["channel"], "expected_revision": 1, "draft": None, "patch": w["initial"]}
    browser.post("editor", path + "drafts", draft)
    w = browser.read(slot=slot)
    draft.pop("patch")
    draft["draft"] = w["draft"]
    browser.post("editor", path + "submissions", draft)
    return path, browser.read("reviewer", slot)


def test_http_int01(setup):
    desk, tokens, d = setup
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        assert client.get(BASE + "works").status_code == 401
        assert client.get(BASE + "health/ready").json()["revision"] == "0009"
        path, w = start(b)
        review = dict(payload(w), accepted=True, position="四页", reason="事实与授权核对完毕")
        b.post("alias", path + "reviews", review, code=409)
        b.post("editor", path + "reviews", review, code=404)
        b.read("other")

        def sign(role):
            return b.post(role, path + "reviews", review, code=(200, 409))

        with ThreadPoolExecutor(2) as pool:
            assert sorted(pool.map(sign, ["reviewer", "other"])) == [200, 409]
        signed = b.read("reviewer")
        deliver = dict(payload(w), approval=signed["approval"])
        k = str(uuid4())
        receipt = b.post("reviewer", path + "deliveries", deliver, k, 202)
        assert b.get("reviewer", "operations/current", k).json()["operation_id"] == receipt["operation_id"]
        assert b.get("other", "operations/current", k).status_code == 404
        assert b.post("reviewer", path + "deliveries", deliver, k)["replayed"]
        b.post("reviewer", path + "deliveries", deliver, code=409)
        w = b.read("reviewer")
        assert w["state"] == "unknown"
        check = "deliveries/" + w["delivery"] + "/checks"
        body = dict(payload(w), work=w["work"], evidence=w["simulated"])
        b.post("reviewer", check, dict(body, evidence=str(uuid4())), code=409)
        b.post("reviewer", check, dict(body, confirmed=True), code=422)
        assert b.post("reviewer", check, body)["state"] == "confirmed"
        assert b.read("editor")["state"] == "confirmed"
        case = {"case": str(desk.intake.case)}
        b.post("admissions", "consultations", case)
        case["consultation"] = b.read("admissions")["consultation"]
        for action in ("enrollments", "attributions"):
            b.post("admissions", action, case)
        for no, (amount, _) in desk.intake.vouchers.items():
            pay = {"case": case["case"], "number": no, "cents": amount}
            b.post("admissions", "payments", pay, code=404)
            b.post("cashier", "payments", dict(pay, cents=amount + 1), code=409)
            report = b.post("cashier", "payments", pay)
            assert b.read("cashier")["net"] == (0 if no == "P01" else 50000)
            verify = "payments/" + report["resource_id"] + "/checks"
            assert b.post("cashier", verify, pay)["state"] == "accept"
            assert b.post("cashier", verify, pay)["state"] == "reuse"
        assert not b.read("admissions")["vouchers"]
    with desk.engine.begin() as c:
        local(c)
        (row,) = summary(c, d)
        assert (row.work_id, row.net, row.people) == (desk.intake.source, 198000, 1)
        for query, count in [
            ("ledger_entry l JOIN voucher v ON v.id=l.voucher_id WHERE v.case_id=:case", 2),
            ("consultation s JOIN enrollment_case k ON k.prospect_id=s.prospect_id WHERE k.id=:case", 1),
            ("contact_link s JOIN enrollment_case k ON k.prospect_id=s.prospect_id WHERE k.id=:case", 2),
            ("delivery d JOIN edition e ON e.id=d.edition_id WHERE e.work_id=:work", 1),
        ]:
            assert (
                c.scalar(
                    text("SELECT count(*) FROM " + query), {"case": desk.intake.case, "work": row.work_id}
                )
                == count
            )
    print("HTTP INT-01 two reviewers, alias denied, receipt lookup, two reports, 1980 CNY / 1")


def test_revision_and_file(setup):
    desk, tokens, _ = setup
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        path, old = start(b, "DY-B")
        review = dict(payload(old), accepted=True, position="00:00", reason="缺少等宽限定")
        assert b.read("limited", "DY-B") is None
        b.post("limited", path + "reviews", review, code=404)
        b.post("reviewer", path + "reviews", review, code=409)
        b.post("reviewer", path + "reviews", dict(review, accepted=False))
        preview = path + "preview/" + old["draft"]
        assert b.get("limited", preview).status_code == 404
        if os.environ.get("APP858_COURSE_RUN"):
            assert b.get("reviewer", preview).content == desk.slots["DY-B"].releases["DY-B-r1"].video
        body = {"channel": "DY", "expected_revision": 1, "draft": old["draft"], "patch": {"release": "DY-B"}}
        b.post("editor", path + "drafts", body)
        b.post("editor", path + "drafts", body, code=409)
        assert b.get("editor", preview).status_code == 404
        new = b.read(slot="DY-B")
        assert new["revision"] == 2 and new["content"] == dict(
            old["content"], release="DY-B", subtitle=desk.slots["DY-B"].releases["DY-B"].subtitle
        )
        assert "00:00" in new["history"][-2]["note"]
        b.post(
            "editor", path + "submissions", {"channel": "DY", "expected_revision": 2, "draft": new["draft"]}
        )
        b.post("reviewer", path + "reviews", review, code=409)
        w = b.read("reviewer", "DY-B")
        assert w["complete"] and w["submission"] != old["submission"]
        signed = b.post(
            "reviewer", path + "reviews", dict(payload(w), accepted=True, reason="已补齐", position="开场")
        )
        b.post(
            "editor",
            path + "drafts",
            dict(body, draft=w["draft"], expected_revision=2, patch={"action": "再练一道"}),
        )
        b.post("reviewer", path + "deliveries", dict(payload(w), approval=signed["resource_id"]), code=409)
        assert b.read("reviewer", "DY-B")["approval"] is None
    print("DY-B scope, lost context, correction, superseded edition and approval blocked")


def test_idempotence_and_revocation(setup):
    desk, tokens, d = setup
    key = str(uuid4())
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        b.read()
        b.post("editor", "briefs", BRIEF, origin="https://example.invalid", code=403)
        b.post("editor", "briefs", BRIEF, code=403, **{"X-CSRF-Token": "wrong"})
        b.post("editor", "briefs", dict(BRIEF, role="editor"), code=422)
        with ThreadPoolExecutor(3) as pool:
            receipts = list(pool.map(lambda _: b.post("editor", "briefs", BRIEF, key), range(3)))
        assert len({r["operation_id"] for r in receipts}) == 1 and sum(r["replayed"] for r in receipts) == 2
        b.post("editor", "briefs", dict(BRIEF, goal="new"), key, 422)
        b.post("editor", "briefs", BRIEF, code=409)
        slot = desk.slots["XHS-A"]
        for rev in (1, 2):
            with desk.engine.begin() as c:
                change(c, slot.scope, d, expected=rev, allow=rev == 2)
            assert b.read()["state"] == "blocked" and "brief" not in b.read()
            assert b.get("editor", "operations/current", key).status_code == 404
            b.post("editor", "briefs", BRIEF, key, 404)
            assert b.read(slot="DY-B")["state"] == "new"
        with desk.engine.begin() as c:
            c.execute(text("UPDATE p032_v1.account SET session_epoch=2 WHERE id=:account"), d)
        assert b.get("editor").status_code == 404
    print("CSRF, scope checks, same key race, suspended then regranted, epoch denied")


def test_rollback(setup):
    desk, tokens, _d = setup
    key = str(uuid4())
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        with desk.engine.begin() as c:
            local(c)
            c.execute(
                text("ALTER TABLE desk_result ADD CONSTRAINT injected CHECK (action<>'briefs') NOT VALID")
            )
        try:
            b.post("editor", "briefs", BRIEF, key, 409)
            assert b.get("editor", "operations/current", key).status_code == 404
            assert b.read()["state"] == "new"
        finally:
            with desk.engine.begin() as c:
                c.execute(text("ALTER TABLE p032_v1.desk_result DROP CONSTRAINT injected"))
        assert not b.post("editor", "briefs", BRIEF, key)["replayed"]
        with desk.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            db = c.connection.driver_connection
            marker = "SELECT tableoid,operation_id FROM p032_v1.desk_result ORDER BY operation_id"
            original = db.execute(marker).fetchall()
            db.execute(plan(command.downgrade, "0009:0008"))
            assert client.get(BASE + "health/ready").status_code == 503
            with pytest.raises(psycopg.errors.RaiseException, match="held desk"):
                db.execute(plan(command.upgrade, "0008:0009"))
            db.execute("ROLLBACK")
            db.execute(plan(command.upgrade, "0008:0009", "restore=held"))
            assert db.execute(marker).fetchall() == original
        assert b.post("editor", "briefs", BRIEF, key)["replayed"]
    print("0009, 219 FK, injected last write abort, held table roundtrip, receipt retained")


@pytest.mark.parametrize("channel", ["chrome", "msedge"])
def test_workflow_browser(setup, channel):
    desk, tokens, d = setup
    with serve(desk=desk) as client:
        env = {**os.environ, "LAB_ORIGIN": str(client.base_url).rstrip("/"), "LAB_CHANNEL": channel}
        env.update(
            {"LAB_" + name.upper(): tokens[name] for name in ("editor", "reviewer", "cashier", "admissions")}
        )
        if os.environ.get("APP858_COURSE_RUN"):
            folder = ROOT / ".local" / "desk-qa"
            folder.mkdir(exist_ok=True)
            env["LAB_SHOTS"] = str(folder)
        subprocess.run(["node", "tests/workflow-lab.mjs"], cwd=ROOT / "web", env=env, timeout=110, check=True)
    with desk.engine.begin() as c:
        local(c)
        (row,) = summary(c, d)
        assert (row.work_id, row.net, row.people) == (desk.intake.source, 198000, 1)
        assert c.execute(
            text("""SELECT count(*),count(f.id),sum(w.revision)
            FROM work w JOIN edition e ON e.work_id=w.id JOIN delivery t ON t.edition_id=e.id
            LEFT JOIN delivery_confirmation f ON f.delivery_id=t.id WHERE w.plan_ref=:inventory"""),
            d,
        ).one() == (2, 2, 3)
        assert (
            c.scalar(
                text("""SELECT count(*) FROM ledger_entry l JOIN voucher v ON v.id=l.voucher_id
            WHERE v.case_id=:id"""),
                {"id": desk.intake.case},
            )
            == 2
        )


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
def test_batch_desk(setup):
    desk, tokens, _d = setup
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        for label in desk.slots:
            path, row = start(b, label)
            accepted = label != "DY-B"
            b.post(
                "reviewer",
                path + "reviews",
                dict(
                    payload(row),
                    accepted=accepted,
                    position="开场",
                    reason="内容核准" if accepted else "补齐等宽条件",
                ),
            )
            if not accepted:
                continue
            signed = b.read("reviewer", label)
            b.post(
                "reviewer", path + "deliveries", dict(payload(signed), approval=signed["approval"]), code=202
            )
            if label != "BL-B":
                sent = b.read("reviewer", label)
                check = "deliveries/" + sent["delivery"] + "/checks"
                assert (
                    b.post(
                        "reviewer", check, dict(payload(sent), work=sent["work"], evidence=sent["simulated"])
                    )["state"]
                    == "confirmed"
                )
        env = {
            **os.environ,
            "LAB_ORIGIN": str(client.base_url).rstrip("/"),
            "LAB_CHANNEL": "chrome",
            "LAB_BATCH": "1",
            "LAB_EDITOR": tokens["editor"],
            "LAB_REVIEWER": tokens["reviewer"],
        }
        if os.environ.get("APP858_COURSE_RUN"):
            folder = ROOT / ".local" / "desk-qa"
            folder.mkdir(exist_ok=True)
            env["LAB_SHOTS"] = str(folder)
        job = desk.notices[0].job
        task = job.task.task

        def home(mode):
            subprocess.run(
                ["node", "tests/workbench-lab.mjs"],
                cwd=ROOT / "web",
                env=dict(env, LAB_HOME_MODE=mode, LAB_TASK=str(task)),
                timeout=45,
                check=True,
            )

        def read_home(role):
            response = b.get(role, "workbench")
            assert response.status_code == 200
            return response.json()

        view = read_home("editor")
        assert view["count"] == 2 and view["exceptions"] == 1
        assert {i["label"] for i in view["items"]} == {"DY-B", "V-02"}
        assert [i["label"] for i in view["messages"]] == ["BL-B"]
        assert [i["label"] for i in read_home("reviewer")["items"]] == ["BL-B"]
        assert b.get("reviewer", f"workbench/media/{task}").status_code == 404
        assert b.get("cashier", "workbench").status_code == 404
        home("normal")
        with desk.engine.begin() as c:
            c.execute(text("SELECT id FROM p032_v1.task WHERE id=:task FOR UPDATE"), {"task": task})
            partial = read_home("editor")
            assert partial["count"] == 1 and partial["gaps"] == ["media"] and not partial["complete"]
            home("partial")
        assert read_home("editor")["count"] == 2
        subprocess.run(["node", "tests/workflow-lab.mjs"], cwd=ROOT / "web", env=env, timeout=110, check=True)
        row = b.read("reviewer", "BL-B")
        with desk.engine.begin() as c:
            rec = desk.notices[0].recovery
            attempt = course_jobs.start(c, job, rec, 3, manual=True)
            assert attempt
            assert course_jobs.record(c, job, rec, attempt, "succeeded", "synthetic-transcript")
        empty = read_home("editor")
        assert empty["complete"] and not empty["count"] and not empty["messages"]
        home("empty")
        with desk.engine.begin() as c:
            c.execute(
                text("UPDATE p032_v1.account SET session_epoch=session_epoch+1 WHERE id=:id"),
                {"id": job.task.account},
            )
        assert b.get("editor", "workbench").status_code == 404
        assert b.get("editor", f"workbench/media/{task}").status_code == 404
        assert row["state"] == "confirmed"
        with desk.engine.begin() as c:
            local(c)
            args = {"delivery": row["delivery"], "plan": desk.plan}
            assert c.execute(
                text("""SELECT count(*),count(f.id),count(e.media_id)
                FROM work w JOIN edition e ON e.work_id=w.id JOIN delivery t ON t.edition_id=e.id
                LEFT JOIN delivery_confirmation f ON f.delivery_id=t.id WHERE w.plan_ref=:plan"""),
                args,
            ).one() == (10, 10, 4)
            records = c.execute(
                text("""SELECT verdict,message_key FROM delivery_observation
                WHERE delivery_id=:delivery ORDER BY recorded_at"""),
                args,
            ).all()
            assert [v.verdict for v in records] == ["unknown", "mismatch", "matched"]
        # Another browser submits the original check with a new key after confirmation.
        b.post(
            "reviewer",
            "deliveries/" + row["delivery"] + "/checks",
            dict(payload(row), work=row["work"], evidence=records[-1].message_key),
            code=409,
        )
        assert b.read("reviewer", "BL-B")["state"] == "confirmed"
    print("MKT-DEL-01 from HTTP to browser: 9/8 -> 10/8 -> 10/9 -> 10/10, BL-B no resend")


def test_subtitle_race(setup):
    desk, tokens, _ = setup
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        b.post("editor", "briefs", dict(BRIEF, slot="DY-B"))
        slot = desk.slots["DY-B"]
        path = "works/" + str(slot.work) + "/"
        b.post(
            "editor",
            path + "drafts",
            {"channel": "DY", "draft": None, "expected_revision": 1, "patch": {"release": "DY-B"}},
        )
        old = b.read(slot="DY-B")
        original = old["content"]["subtitle"]
        version = {"channel": "DY", "draft": old["draft"], "expected_revision": 1}
        for bad in (
            "",
            original.replace("15.080", "30.000"),
            original.replace("11.000", "02.000"),
            original.replace("横轴", "<b>横轴</b>"),
        ):
            b.post(
                "editor", path + "drafts", dict(version, patch={"subtitle": bad}), code=409 if bad else 422
            )

        def edit(line):
            body = dict(version, patch={"subtitle": original.replace("请保留", line)})
            return b.post("editor", path + "drafts", body, code=(200, 409))

        with ThreadPoolExecutor(2) as pool:
            assert sorted(pool.map(edit, ["请留下", "务必保留"])) == [200, 409]
        new = b.read(slot="DY-B")
        assert new["revision"] == 2
        assert {k for k in old["content"] if old["content"][k] != new["content"][k]} == {"subtitle"}
        changed = {"channel": "DY", "draft": new["draft"], "expected_revision": 2}
        b.post("editor", path + "submissions", changed, code=409)
        b.post("editor", path + "drafts", dict(changed, patch={"subtitle": original}))
        corrected = b.read(slot="DY-B")
        assert corrected["revision"] == 3 and corrected["content"] == old["content"]
        b.post(
            "editor",
            path + "submissions",
            {"channel": "DY", "draft": corrected["draft"], "expected_revision": 3},
        )
    print("AC05 concurrent subtitle-only edit, overlap, out-of-duration, re-render gate")


def test_late_config_and_wait_limit(setup):
    from dataclasses import replace

    desk, tokens, _ = setup
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        path, row = start(b, "DY-B")
        body = dict(payload(row), accepted=False, position="00:00", reason="缺等宽条件")
        key = str(uuid4())
        with desk.engine.begin() as c:
            c.execute(
                text("SELECT id FROM p032_v1.work WHERE id=:id FOR UPDATE"), {"id": desk.slots["DY-B"].work}
            )
            b.post("reviewer", path + "reviews", body, key, 503)
        assert b.get("reviewer", "operations/current", key).status_code == 404
        assert b.read("reviewer", "DY-B")["state"] == "review"
        assert not b.post("reviewer", path + "reviews", body, key)["replayed"]
    slot = desk.slots["DY-B"]
    releases = dict(slot.releases)
    releases["DY-B-r1"] = replace(releases["DY-B-r1"], complete=True)
    switched = replace(desk, slots={**desk.slots, "DY-B": replace(slot, releases=releases)})
    with serve(desk=switched) as client:
        b = Browser(client, tokens)
        assert b.read("reviewer", "DY-B")["state"] == "blocked"
        assert b.get("reviewer", "operations/current", key).status_code == 404
        assert b.get("editor", path + "preview/" + row["draft"]).status_code == 404
    with serve(desk=desk) as client:
        assert Browser(client, tokens).get("reviewer", "operations/current", key).status_code == 200
    print("Timeout rollback, service restart, mismatched source pin and same-key lookup")


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
def test_workbench_isolation(setup):
    desk, tokens, d = setup
    job = desk.notices[0].job
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        path, w = start(b, "DY-B")
        b.post(
            "reviewer", path + "reviews", dict(payload(w), accepted=False, position="开场", reason="补前提")
        )
        assert b.get("editor", "workbench").json()["count"] == 2
        with desk.engine.begin() as c:
            c.execute(
                text("SELECT id FROM p032_v1.permit_scope WHERE id=:id FOR UPDATE"),
                {"id": desk.slots["DY-B"].permit.scope},
            )
            partial = b.get("editor", "workbench").json()
            assert partial["gaps"] == ["content"] and partial["overview"] is None
            assert [r["label"] for r in partial["items"]] == ["V-02"]
            c.execute(text("SELECT id FROM p032_v1.task WHERE id=:id FOR UPDATE"), {"id": job.task.task})
            both = b.get("editor", "workbench").json()
            assert both["gaps"] == ["content", "media"] and not both["complete"] and both["count"] == 0
        with desk.engine.begin() as c:
            c.execute(
                text("INSERT INTO p032_v1.grant_revocation VALUES(:grant,:proof,now())"),
                {"grant": job.task.grant, "proof": d["permission"]},
            )
        current = b.get("editor", "workbench").json()
        assert current["complete"] and current["count"] == 1 and current["exceptions"] == 0
        assert current["items"][0]["label"] == "DY-B"
        assert b.get("editor", f"workbench/media/{job.task.task}").status_code == 404
        assert b.read(slot="DY-B")["state"] == "returned"
        with desk.engine.begin() as c:
            calls = c.scalar(
                text("SELECT count(*) FROM p032_v1.attempt WHERE step_id=:step"), {"step": job.task.step}
            )
            assert calls == 1
    print("UI-HOME-01 opposite gap, two timeouts, grant revoked: old link denied, zero retries")
