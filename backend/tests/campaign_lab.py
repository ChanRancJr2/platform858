"""INT-01 / MKT-01 synthetic simulation, 2026-12-20. Local disposable PG17 only."""

import json
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from app import campaign, enrollment
from app import course_jobs as jobs
from app.campaign import Operator
from app.campaign_api import CampaignAccess, dashboard
from app.impact import Adoption, InvalidRecord, seal_draft
from app.materials import Scope, decide
from app.retrieval import Insufficient
from app.snapshots import COOKIE
from impact_lab import deployed, proof
from material_lab import file, materials
from postgres_lab import migrated, plan, sample
from report_lab import reporting, serve
from retrieval_lab import search
from sqlalchemy import text
from tests.course_gallery import ARTICLES
from tests.course_lab import CUTS
from tests.course_sources import ROOT, digest
from vector_lab import database, vectors

TIME = datetime(2026, 11, 15, tzinfo=UTC)


@pytest.fixture(scope="module")
def engine(vectors):
    with vectors.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
        db = c.connection.driver_connection
        db.execute(plan(command.upgrade, "0006:0007"))
        sql = plan(command.upgrade, "0007:0008")
        with pytest.raises(psycopg.errors.DivisionByZero):
            db.execute(sql.replace("COMMIT;", "SELECT 1/0; COMMIT;"))
        db.execute("ROLLBACK")
        assert db.execute("SELECT version_num FROM public.platform858_revision").fetchone() == ("0007",)
        db.execute(sql)
        assert db.execute("""SELECT count(*),bool_and(convalidated) FROM pg_constraint
            WHERE connamespace='p032_v1'::regnamespace AND contype='f'""").fetchone() == (214, True)
    return vectors


def local(c):
    c.execute(text("SET LOCAL search_path=p032_v1,pg_catalog,pg_temp"))


def insert(c, sql, d, **kwargs):
    return c.execute(text(sql), dict(d, **kwargs))


def asset(c, d, length, checksum):
    version, obj = uuid4(), uuid4()
    insert(c, "INSERT INTO asset VALUES(:obj,:org,:ref)", d, obj=obj, ref=proof(c, d, "source", obj))
    insert(
        c,
        """INSERT INTO asset_version
        (id,asset_id,version_no,file_ref,digest,file_kind,duration_ms,registered_ref)
        VALUES(:v,:obj,1,gen_random_uuid(),:hash,'mp4',:ms,:reg)""",
        d,
        v=version,
        obj=obj,
        hash=checksum,
        ms=length * 1000,
        reg=proof(c, d, "registration", version),
    )
    return version


def permit(c, d, version, purpose):
    scope = Scope(d["org"], version, purpose, d["audience"])
    key = uuid4()
    insert(
        c,
        "INSERT INTO permit_scope VALUES(:s,:v,:purpose,:audience,NULL)",
        d,
        s=key,
        v=version,
        purpose=purpose,
    )
    return scope, decide(
        c, scope, expected=0, allow=True, person=d["person"], reason=proof(c, d, "permit_reason", key)
    )


def release(c, d):
    d["audience"] = uuid4()
    insert(c, "INSERT INTO applicability VALUES(:audience,:org,'course',gen_random_uuid())", d)


def make_job(c, t, d, length, *, checksum=None):
    version = asset(c, d, length, checksum or f"source-{length}")
    scope, auth = permit(c, d, version, "processing")
    task = replace(t, task=uuid4(), step=uuid4(), grant=uuid4(), issued_ref=uuid4(), input_id=uuid4())
    job = jobs.Job(task, scope, auth)
    args = dict(
        d,
        **vars(task),
        inventory=uuid4(),
        ceiling=uuid4(),
        hash=job.inventory,
        scopes=[b.scope_id for b in task.basis],
    )
    for sql in [
        """INSERT INTO version_ref VALUES
        (:inventory,:org,'04','inventory',gen_random_uuid(),1,:source,gen_random_uuid(),:hash,now()),
        (:ceiling,:org,'04','ceiling',gen_random_uuid(),1,:source,gen_random_uuid(),:hash,now())""",
        """INSERT INTO evidence(id,org_id,environment_ref,issuer,kind,object_ref,digest,recorded_at)
        VALUES(:issued_ref,:org,:env,'lab','delegation',:grant,:hash,now())""",
        "INSERT INTO input_version VALUES(:input_id,:task,1,:inventory)",
        """INSERT INTO task_grant VALUES
            (:grant,:input_id,:account,:person,'transcribe','processing',:ceiling,:issued_ref)""",
        "INSERT INTO task VALUES(:task,'04',:input_id,:grant,NULL,'queued',1,now())",
        "INSERT INTO task_step VALUES(:step,:task,'transcribe')",
        """INSERT INTO grant_identity SELECT :grant,:account,:person,id,kind,account_id,1
            FROM identity_scope WHERE person_id=:person AND id=ANY(:scopes)""",
    ]:
        insert(c, sql, args)
    return job


def test_independent_sources(engine, sample):
    t, d, _ = sample
    rec = d["recovery"]
    with engine.begin() as c:
        local(c)
        release(c, d)
        a, b = [make_job(c, t, d, n) for n in (7200, 2700)]
        first, failed = [jobs.start(c, j, rec, 1) for j in (a, b)]
    with engine.begin() as c:
        assert jobs.record(c, a, rec, first, "succeeded", "v01-vtt")
        assert jobs.record(c, b, rec, failed, "failed", "explicit-failure")
        assert jobs.ready(c, [a], rec) and not jobs.ready(c, [a, b], rec)

    def retry(_):
        with engine.begin() as c:
            return jobs.start(c, b, rec, 3, manual=True)

    with ThreadPoolExecutor(3) as pool:
        (attempt,) = filter(None, pool.map(retry, range(3)))
    with engine.begin() as c:
        assert not jobs.record(c, b, rec, failed, "succeeded", "late")
        assert jobs.record(c, b, rec, attempt, "unknown", "timeout")
    with engine.begin() as c:
        assert not jobs.start(c, b, rec, 5, manual=True)
        assert not jobs.record(c, b, rec, attempt, "succeeded", "late")
        assert jobs.record(c, b, rec, attempt, "succeeded", "lookup", reconciled=True)
        assert jobs.ready(c, [a, b], rec)
        local(c)
        assert c.execute(
            text("""SELECT sum(v.duration_ms),sum(v.duration_ms*(a.n-1))
          FROM asset_version v JOIN version_ref r ON r.digest IN (:a,:b) AND r.kind='ceiling'
          JOIN task_grant g ON g.ceiling_ref=r.id JOIN task t ON t.grant_id=g.id
          JOIN task_step s ON s.task_id=t.id
          JOIN LATERAL (SELECT count(*) n FROM attempt WHERE step_id=s.id) a ON true
          WHERE (v.id=:va AND r.digest=:a) OR (v.id=:vb AND r.digest=:b)"""),
            dict(a=a.inventory, b=b.inventory, va=a.scope.version, vb=b.scope.version),
        ).one() == (9900000, 2700000)
        sid = b.permit.scope
        for rev, allowed in [(1, False), (2, True)]:
            decide(
                c,
                b.scope,
                expected=rev,
                allow=allowed,
                person=d["person"],
                reason=proof(c, d, "permit_reason", sid),
                scan=None if allowed else proof(c, d, "suspension_scan", sid),
            )
        with pytest.raises(Insufficient):
            jobs.ready(c, [b], rec)
        assert jobs.ready(c, [a], rec)
    print("165 source minutes + 45 retry exposure, one retry, lookup only, revoked job stays blocked")


def work(c, d, label):
    key = uuid4()
    insert(
        c,
        "INSERT INTO work VALUES(:w,:env,:inventory,:ch,:n,1)",
        d,
        w=key,
        ch=label.split("-")[0],
        n=1 if label.endswith("A") else 2,
    )
    return key


def cases(c, d, count):
    local(c)
    for kind in ("term", "course", "issuer"):
        d[kind] = uuid4()
        insert(c, "INSERT INTO scope_object VALUES(:id,:org,:kind,'simulation')", d, id=d[kind], kind=kind)
    result = []
    for _ in range(count):
        p, key = uuid4(), uuid4()
        insert(c, "INSERT INTO prospect VALUES(:p,:org,:ref)", d, p=p, ref=proof(c, d, "prospect", p))
        insert(c, "INSERT INTO enrollment_case VALUES(:id,:org,:term,:course,:p)", d, id=key, p=p)
        result.append(key)
    return result


def actor(d, role, items):
    return Operator(d["org"], d["person"], role, frozenset(items), d["env"])


def summary(c, d):
    keys = d["term"], d["course"]
    return enrollment.totals(c, actor(d, "analyst", keys), *keys)


@pytest.mark.parametrize("early", [False, True])
def test_installments(engine, sample, early):
    _, d, _ = sample
    with engine.begin() as c:
        (case,) = cases(c, d, 1)
        cashier = actor(d, "cashier", [case])
        sales = actor(d, "admissions", [case])
        with pytest.raises(InvalidRecord):
            enrollment.post(c, sales, case, d["issuer"], "0017", 50000, TIME)
        if not early:
            enrollment.confirm(c, sales, case, "enrollment", "registered")
        result, first = enrollment.post(c, cashier, case, d["issuer"], "0017", 50000, TIME)
        assert result == "accept" and summary(c, d)[0].people == int(not early)
        if early:
            enrollment.confirm(c, sales, case, "enrollment", "registered")

    def submit(_):
        with engine.begin() as c:
            return enrollment.post(c, cashier, case, d["issuer"], "P02", 148000, TIME)[0]

    with ThreadPoolExecutor(3) as pool:
        assert sorted(pool.map(submit, range(3))) == ["accept", "reuse", "reuse"]
    with engine.begin() as c:
        for no in ("17", "P02"):
            assert enrollment.post(c, cashier, case, d["issuer"], no, 100, TIME)[0] == "conflict"
        assert summary(c, d)[0][4:] == (198000, 1)

    def refund(n):
        with engine.begin() as c:
            try:
                return enrollment.post(c, cashier, case, d["issuer"], f"R{n}", 30000, TIME, original=first)[0]
            except InvalidRecord as e:
                return str(e)

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(refund, [1, 2])) == ["accept", "refund limit"]
    with engine.begin() as c:
        assert summary(c, d)[0].net == 168000


def simulate(c, d, keys, works):
    local(c)
    sales = actor(d, "admissions", keys)
    cashier = actor(d, "cashier", keys)
    for i, (case, label) in enumerate(
        zip(keys, ["XHS-A", "XHS-B", "WX-A", "ZH-B", "pending", "DY-A", "BL-B", "unknown"])
    ):
        p = c.scalar(text("SELECT prospect_id FROM enrollment_case WHERE id=:case"), dict(case=case))
        consult = None
        if i != 5:
            consult = uuid4()
            insert(c, "INSERT INTO consultation VALUES(:id,:p,:person,1)", d, id=consult, p=p)
        src = (works[label],) if label in works else ((works["BL-A"], works["DY-B"]) if i == 4 else ())
        for ch in ["dm", "wechat"] if i == 0 else ["dm" if i in (1, 3, 5) else "wechat"]:
            contact = uuid4()
            ref = proof(c, d, "contact", contact)
            insert(
                c,
                "INSERT INTO contact VALUES(:id,:ch,:w,:ts,:ref)",
                d,
                id=contact,
                ch=ch,
                w=works.get(label),
                ts=TIME,
                ref=ref,
            )
            insert(
                c,
                "INSERT INTO contact_link VALUES(:id,1,:p,:consult,true,:ref)",
                d,
                id=contact,
                p=p,
                consult=consult,
                ref=ref,
            )
        enrollment.confirm(c, sales, case, "attribution", str(src), sources=src)
        if i in (0, 2, 4, 6, 7):
            enrollment.confirm(c, sales, case, "enrollment", "confirmed")
    posts = {}
    for i, n, amount, orig in [
        (0, 1, 50000, 0),
        (0, 2, 148000, 0),
        (0, 2, 148000, 0),
        (2, 3, 168000, 0),
        (2, 4, 20000, 3),
        (4, 5, 198000, 0),
        (6, 6, 198000, 0),
        (6, 7, 198000, 6),
        (7, 8, 168000, 0),
    ]:
        if i >= len(keys):
            continue
        status, key = enrollment.post(
            c, cashier, keys[i], d["issuer"], f"P{n:02}", amount, TIME, original=posts.get(orig)
        )
        assert status == ("reuse" if n in posts else "accept")
        posts[n] = key
    return summary(c, d)


def test_mkt01(engine, sample):
    _, d, _ = sample
    with engine.begin() as c:
        keys = cases(c, d, 8)
        works = {k: work(c, d, k) for k in ("XHS-A", "XHS-B", "WX-A", "ZH-B", "BL-A", "DY-B", "DY-A", "BL-B")}
        rows = simulate(c, d, keys, works)
        assert tuple(sum(r[i] for r in rows) for i in range(2, 6)) == (930000, 218000, 712000, 4)
        assert {r.attribution: r.net for r in rows if not r.work_id} == {"unknown": 168000, "pending": 198000}
        assert c.execute(
            text("""SELECT count(*),count(distinct prospect_id),count(distinct consultation_id)
            FROM contact_link JOIN prospect p ON p.id=prospect_id WHERE p.org_id=:org"""),
            d,
        ).one() == (9, 8, 7)
        print("MKT-01 9/8/7, paid 930000 refunded 218000 net 712000 people 4")
        m05 = keys[4]
        sales = actor(d, "admissions", [m05])
        enrollment.reattribute(c, sales, m05, 1, works["BL-A"], "verified unique")
        assert sum(r.net for r in summary(c, d) if r.work_id == works["BL-A"]) == 198000
        with pytest.raises(InvalidRecord):
            enrollment.reattribute(c, sales, m05, 2, works["DY-B"], "revised", reviewer=sales)
        other = uuid4()
        insert(c, "INSERT INTO person VALUES(:id,:org,gen_random_uuid())", d, id=other)
        enrollment.reattribute(
            c, sales, m05, 2, works["DY-B"], "correction", reviewer=replace(sales, person=other)
        )
        changed = summary(c, d)
        assert sum(r.net for r in changed) == 712000 and sum(r.people for r in changed) == 4
        assert sum(r.net for r in changed if r.work_id == works["DY-B"]) == 198000


def media_inputs():
    run = os.environ.get("APP858_COURSE_RUN")
    if not run:
        return {
            name: dict(
                digest=sha256(name.encode()).hexdigest(),
                duration=length,
                edition="synthetic-processed-release-" + ref,
                shots=[dict(source=b) for b in bounds],
            )
            for name, (ref, bounds, *_) in CUTS.items()
            for length in [sum(b - a for a, b in bounds)]
        }
    if not re.fullmatch("p07-[a-z0-9-]+", run):
        raise ValueError("use the controlled local run")
    folder = ROOT / ".local" / run
    report = json.loads((folder / "report.json").read_text("utf8"))
    for name in CUTS:
        item = report["cuts"][name]
        assert digest(folder / (name + ".mp4")) == item["digest"]
        assert item["source"] == CUTS[name][0]
        assert digest(folder / (item["source"] + "-clean.mp4")) == item["edition"]
        assert [tuple(s["source"]) for s in item["shots"]] == CUTS[name][1]
    return report["cuts"]


def stage(c, d, key, w, revision, source, items):
    local(c)
    video = key in CUTS
    checksum = items[key]["digest"] if video else sha256(json.dumps(ARTICLES[key]).encode()).hexdigest()
    fields = "final draft trial edition sid recipe product"
    x = dict(
        d,
        **{name: uuid4() for name in fields.split()},
        w=w,
        rev=revision,
        ch=key.split("-")[0],
        checksum=checksum,
        media=None,
        aspect=("16:9" if key.startswith("BL") else "9:16") if video else "3:4",
        fmt="video" if video else "text",
    )
    if revision > 1:
        assert insert(c, "UPDATE work SET revision=:rev WHERE id=:w AND revision=:rev-1", x).rowcount == 1
    insert(
        c,
        """INSERT INTO version_ref VALUES
      (:final,:org,'01','final',:w,:rev,:source,gen_random_uuid(),:checksum,now()),
      (:recipe,:org,'02','template',gen_random_uuid(),1,:source,gen_random_uuid(),:fmt,now())""",
        x,
    )
    insert(c, "INSERT INTO draft_version VALUES(:draft,:w,:rev,:person,:final,:permission)", x)
    bounds = [(0, 6000)]
    if video:
        x.update(media=uuid4(), output=asset(c, d, items[key]["duration"], checksum))
        insert(c, "INSERT INTO media_product VALUES(:product,:w,:recipe)", x)
        insert(c, "INSERT INTO media_version VALUES(:media,:product,:rev,:aspect,:final,:output,:proof)", x)
        offset = 2500 if CUTS[key][0] == "V-01" else 480
        bounds = [
            ((a - offset) * 1000, (b - offset) * 1000) for a, b in (s["source"] for s in items[key]["shots"])
        ]
    scope, auth = source
    adopted = []
    positions = {}
    for media in [None, x["media"]] if video else [None]:
        target = uuid4()
        uses = []
        for i, (a, b) in enumerate(bounds, 1):
            uid, loc = uuid4(), uuid4()
            if video and i not in positions:
                positions[i] = loc
                insert(
                    c,
                    """INSERT INTO location(id,asset_version_id,loc_no,kind,track_no,start_ms,end_ms)
                       VALUES(:loc,:v,:n,'media',1,:a,:b)""",
                    x,
                    loc=loc,
                    v=scope.version,
                    n=(2000 if key.startswith("BL") else 0) + revision * 100 + i,
                    a=a,
                    b=b,
                )
            elif video:
                loc = positions[i]
            else:
                loc = d["page"]
            uses.append(
                Adoption(
                    uid, "picture" if media else "copy", i, scope, auth, loc, proof(c, d, "actual_use", uid)
                )
            )
            adopted.append((target, uid))
        seal_draft(
            c,
            org=d["org"],
            purpose="admissions",
            audience=d["audience"],
            draft=None if media else x["draft"],
            media=media,
            target=target,
            manifest=proof(c, d, "use_manifest", target),
            checked=proof(c, d, "use_check", target),
            expected_count=len(uses),
            uses=tuple(uses),
        )
    x["trial"], approved = campaign.trial(
        c,
        actor(d, "editor", [x["recipe"]]),
        x["recipe"],
        x["final"],
        x["fmt"],
        x["aspect"],
        approved=True,
        regions=[(410, 170, 940, 426)] if video else [(0, 0, 600, 248)],
        viewport=(0, 0, 960, 540) if video else (0, 0, 600, 248),
    )
    assert approved
    for sql in [
        "INSERT INTO edition VALUES(:edition,:w,:ch,:draft,:media,:final,:proof,:trial)",
        "INSERT INTO edition_maker VALUES(:edition,:person)",
        "INSERT INTO submission VALUES(:sid,:edition,:ch,:proof,:count,clock_timestamp())",
    ]:
        insert(c, sql, x, count=len(adopted))
    for i, (target, uid) in enumerate(adopted, 1):
        insert(c, "INSERT INTO submission_item VALUES(:sid,:i,:target,:uid)", x, i=i, target=target, uid=uid)
    return x


def test_int01(engine, sample, file):
    _, d, _ = sample
    scope, _ = file
    items = media_inputs()
    with engine.begin() as c:
        local(c)
        granted = decide(c, scope, expected=0, allow=True, person=d["person"], reason=d["why"])
        video = permit(c, d, asset(c, d, 70, items["DY-B"]["edition"]), "admissions")
        xhs, dy = work(c, d, "XHS-A"), work(c, d, "DY-B")
        x = stage(c, d, "XHS-A", xhs, 1, (scope, granted), items)
        old = stage(c, d, "DY-B-r1", dy, 1, video, items)
        reviewer = uuid4()
        insert(c, "INSERT INTO person VALUES(:id,:org,gen_random_uuid())", d, id=reviewer)
        op = actor(dict(d, person=reviewer), "reviewer", [x["sid"], old["sid"]])
        with pytest.raises(InvalidRecord):
            campaign.review(c, replace(op, person=d["person"]), x["sid"], True, "self")
        campaign.review(c, op, x["sid"], True, "four pages")
        campaign.review(c, op, old["sid"], False, "missing equal widths 2500-2515")
        with pytest.raises(InvalidRecord):
            campaign.dispatch(c, op, old["sid"])
        assert not c.scalar(text("SELECT count(*) FROM delivery WHERE submission_id=:sid"), x)
        delivery, new = campaign.dispatch(c, op, x["sid"])
        assert (
            new
            and campaign.reconcile(c, op, x["sid"], delivery, "x", "XHS", x["edition"], x["checksum"], TIME)
            == "confirmed"
        )
        (case,) = cases(c, d, 1)
        (row,) = simulate(c, d, [case], {"XHS-A": xhs})
        assert row.work_id == xhs and (row.net, row.people) == (198000, 1)
        new = stage(c, d, "DY-B", dy, 2, video, items)
        sid = new["sid"]
        op = replace(op, assigned=op.assigned | {sid})
        with pytest.raises(InvalidRecord):
            campaign.dispatch(c, op, old["sid"])
        with pytest.raises(InvalidRecord):
            campaign.dispatch(c, op, sid)
        campaign.review(c, op, sid, True, "context restored")

    def send(_):
        with engine.begin() as c:
            return campaign.dispatch(c, op, sid)

    with ThreadPoolExecutor(3) as pool:
        results = list(pool.map(send, range(3)))
    did = results[0][0]
    assert len({r[0] for r in results}) == 1 and sum(r[1] for r in results) == 1
    with engine.begin() as c:
        assert (
            campaign.reconcile(c, op, sid, did, "pending", "DY", new["edition"], new["checksum"]) == "unknown"
        )

    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        db = conn.connection.driver_connection
        marker = "SELECT tableoid,id FROM p032_v1.ledger_entry ORDER BY id"
        original = db.execute(marker).fetchall()
        db.execute(plan(command.downgrade, "0008:0007"))
        assert db.execute(marker.replace("p032_v1.", "p07_campaign_held.")).fetchall() == original
        with pytest.raises(psycopg.errors.RaiseException, match="held campaign"):
            db.execute(plan(command.upgrade, "0007:0008"))
        db.execute("ROLLBACK")
        db.execute(plan(command.upgrade, "0007:0008", "restore=held"))
        assert db.execute(marker).fetchall() == original

    assert send(0) == (did, False)
    with engine.begin() as c:
        assert (
            campaign.reconcile(c, op, sid, did, "wrong", "DY", old["edition"], old["checksum"], TIME)
            == "mismatch"
        )
        count = text("SELECT count(*) FROM p032_v1.delivery_confirmation WHERE delivery_id IN (:x,:y)")
        assert c.scalar(count, dict(x=delivery, y=did)) == 1
        for message, expected in [("ok", "confirmed"), ("ok", "duplicate"), ("same", "duplicate")]:
            assert (
                campaign.reconcile(c, op, sid, did, message, "DY", new["edition"], new["checksum"], TIME)
                == expected
            )
            assert c.scalar(count, dict(x=delivery, y=did)) == 2
        decide(c, scope, expected=1, allow=False, person=d["person"], reason=d["why"], scan=d["scan"])
        with pytest.raises(InvalidRecord, match="permission"):
            campaign.dispatch(c, op, x["sid"])
        assert campaign.dispatch(c, op, sid) == (did, False)
    print("INT-01 XHS-A 198000/1, DY-B rejected then signed, unknown survived 0008 rollback, 1->2->2")


def test_delivery_batch(engine, sample, file):
    _, d, token = sample
    scope, _ = file
    access = CampaignAccess(engine, d["org"], d["group_key"], d["role_key"], d["inventory"])
    items = media_inputs()
    reviewer = uuid4()

    def operator(x):
        return actor(dict(d, person=reviewer), "reviewer", [x["sid"]])

    def counts(c, signed, published):
        data = dashboard(c, access)
        assert (len(data["items"]), data["signed"], data["published"]) == (10, signed, published)
        print("MKT-DEL-01", signed, published)

    def observe(c, x, did, message, when):
        return campaign.reconcile(
            c, operator(x), x["sid"], did, message, x["ch"], x["edition"], x["checksum"], when
        )

    with engine.begin() as c:
        local(c)
        insert(c, "INSERT INTO person VALUES(:id,:org,gen_random_uuid())", d, id=reviewer)
        permitted = decide(c, scope, expected=0, allow=True, person=d["person"], reason=d["why"])
        sources = {
            name: permit(c, d, asset(c, d, length, items[key]["edition"]), "admissions")
            for name, key, length in [("V-01", "DY-B", 70), ("V-02", "BL-A", 60)]
        }
        staged = {}
        for key in [*ARTICLES, "DY-A", "DY-B-r1", "BL-A", "BL-B"]:
            source = sources[CUTS[key][0]] if key in CUTS else (scope, permitted)
            x = stage(c, d, key, work(c, d, key.removesuffix("-r1")), 1, source, items)
            staged[key] = x
            campaign.review(c, operator(x), x["sid"], key != "DY-B-r1", "review:" + key)
        counts(c, 9, 0)
        for key, x in staged.items():
            if key == "DY-B-r1":
                continue
            did, created = campaign.dispatch(c, operator(x), x["sid"])
            assert created
            if key == "BL-B":
                pending = did
                assert observe(c, x, did, "timeout", None) == "unknown"
            else:
                assert observe(c, x, did, "match", TIME) == "confirmed"
        counts(c, 9, 8)
    with serve(campaign=access) as client:
        path = "/api/v1/campaign/deliveries"
        assert client.get(path).status_code == 401
        assert client.get("/api/v1/health/ready").json()["revision"] == "0008"
        subprocess.run(
            ["node", "tests/campaign-lab.mjs"],
            cwd=ROOT / "web",
            env={**os.environ, "LAB_ORIGIN": str(client.base_url).rstrip("/"), "LAB_SESSION": token},
            timeout=65,
            check=True,
        )
        client.cookies.set(COOKIE, token)
        with engine.begin() as c:
            y = stage(c, d, "DY-B", staged["DY-B-r1"]["w"], 2, sources["V-01"], items)
            campaign.review(c, operator(y), y["sid"], True, "restored")
            counts(c, 10, 8)
            did, created = campaign.dispatch(c, operator(y), y["sid"])
            assert created and observe(c, y, did, "match", TIME) == "confirmed"
            counts(c, 10, 9)
            x = staged["BL-B"]
            assert campaign.dispatch(c, operator(x), x["sid"]) == (pending, False)
            assert observe(c, x, pending, "lookup", None) == "unknown"
            assert (
                campaign.reconcile(
                    c, operator(x), x["sid"], pending, "wrong", "BL", uuid4(), x["checksum"], TIME
                )
                == "mismatch"
            )
            counts(c, 10, 9)
            assert observe(c, x, pending, "success", TIME) == "confirmed"
            assert observe(c, x, pending, "success", TIME) == "duplicate"
            counts(c, 10, 10)
        assert client.get(path).json()["published"] == 10
        with engine.begin() as c:
            insert(c, "UPDATE p032_v1.web_session SET revoked_at=now() WHERE id=:session", d)
        assert client.get(path).status_code == 401


@pytest.mark.parametrize("delta,expected", [(-1, "withdraw"), (1, "incident"), (None, "investigate")])
def test_late_receipt(engine, sample, file, delta, expected):
    from app.impact import record_receipt

    _, d, _ = sample
    scope, _ = file
    access = CampaignAccess(engine, d["org"], d["group_key"], d["role_key"], d["inventory"])
    with engine.begin() as c:
        local(c)
        auth = decide(c, scope, expected=0, allow=True, person=d["person"], reason=d["why"])
        x = stage(c, d, "XHS-A", work(c, d, "XHS-A"), 1, (scope, auth), {})
        reviewer = uuid4()
        insert(c, "INSERT INTO person VALUES(:id,:org,gen_random_uuid())", d, id=reviewer)
        op = actor(dict(d, person=reviewer), "reviewer", [x["sid"]])
        campaign.review(c, op, x["sid"], True, "checked")
        did, _ = campaign.dispatch(c, op, x["sid"])
        decide(c, scope, expected=1, allow=False, person=d["person"], reason=d["why"], scan=d["scan"])
        stop = insert(
            c, "SELECT valid_from FROM permit_decision WHERE scope_id=:marketing AND rev=2", d
        ).scalar_one()
        assert dashboard(c, access)["items"][0]["status"] == "blocked"
        at = stop + timedelta(minutes=delta) if delta is not None else None
        args = (c, op, x["sid"], did, "late", "XHS", x["edition"])
        assert campaign.reconcile(*args, x["checksum"], at) == expected
        with pytest.raises(InvalidRecord, match="receipt key conflict"):
            campaign.reconcile(*args, "altered", at)
        if delta is not None:
            assert dashboard(c, access)["items"][0]["status"] == "withdrawal"
            record_receipt(c, d["org"], did, proof(c, d, "withdraw_receipt", did))
            assert dashboard(c, access)["items"][0]["status"] == "withdrawn"
        assert dashboard(c, access)["published"] == 0


def test_template_and_return(engine, sample):
    _, d, _ = sample
    items = media_inputs()
    with engine.begin() as c:
        local(c)
        release(c, d)
        version = asset(c, d, 70, items["DY-B"]["edition"])
        source = permit(c, d, version, "admissions")
        external = permit(c, d, version, "external_edit")
        x = stage(c, d, "DY-B-r1", work(c, d, "DY-B"), 1, source, items)
        template = x["recipe"]
        editor = actor(d, "editor", [template])
        video = actor(d, "video_editor", [x["product"]])

        def check(aspect, right, ref):
            return campaign.trial(
                c,
                editor,
                template,
                ref,
                "video",
                aspect,
                approved=True,
                regions=[(410, 170, 940, 426)],
                viewport=(0, 0, right, 540),
            )

        blocked, ok = check("9:16", 720, d["inventory"])
        assert not ok
        horizontal, ok = check("16:9", 960, d["inventory"])
        assert ok
        fixed, ok = check("9:16", 960, d["ceiling"])
        assert ok
        checksum = items["DY-B"]["digest"]
        output = asset(c, d, 21, checksum)

        def send(trial, permits, expected=1):
            return campaign.accept_return(
                c, video, x["product"], expected, "9:16", trial, d["ceiling"], output, checksum, permits
            )

        for trial in (blocked, horizontal):
            with pytest.raises(InvalidRecord):
                send(trial, [external])
        with pytest.raises(InvalidRecord):
            send(fixed, [source])
        key, new = send(fixed, [external])
        assert new and send(fixed, [external]) == (key, False)
        with pytest.raises(InvalidRecord):
            send(fixed, [external], 0)
        assert insert(c, "SELECT count(*) FROM media_version WHERE product_id=:product", x).scalar_one() == 2


def test_handover(engine, sample):
    _, d, _ = sample
    with engine.begin() as c:
        (case,) = cases(c, d, 1)
        simulate(c, d, [case], {"XHS-A": work(c, d, "XHS-A")})
        consult = insert(c, "SELECT id FROM consultation WHERE handler_id=:person", d).scalar_one()
        sender = actor(d, "admissions", [consult])
        candidates = []
        for _ in range(2):
            other = uuid4()
            insert(c, "INSERT INTO person VALUES(:id,:org,gen_random_uuid())", d, id=other)
            candidates.append(replace(sender, person=other))
        with pytest.raises(InvalidRecord):
            enrollment.transfer(
                c, replace(sender, assigned=frozenset()), candidates[0], consult, 1, "no longer assigned"
            )

    def accept(receiver):
        with engine.begin() as c:
            try:
                return enrollment.transfer(c, sender, receiver, consult, 1, "accepted")
            except InvalidRecord as e:
                assert str(e) == "stale transfer"
                return None

    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(accept, candidates)).count(2) == 1
    with engine.begin() as c:
        assert (
            c.scalar(
                text("SELECT count(*) FROM p032_v1.handler_change WHERE consultation_id=:id"),
                dict(id=consult),
            )
            == 1
        )

@pytest.mark.parametrize("accept", [True, False])
def test_refund_hold_conversion_and_race(engine, sample, accept):
    """I10. A 100-yuan hold and two concurrent refunds against a single 500-yuan payment."""
    _, d, _ = sample
    with engine.begin() as c:
        case, other = cases(c, d, 2)
        cashier = actor(d, "cashier", [case, other])
        issuer = d["issuer"]
        _, base = enrollment.post(c, cashier, case, issuer, "0017", 50000, TIME)
        with pytest.raises(InvalidRecord):
            enrollment.post(c, cashier, case, issuer, "R0", 10000, TIME - timedelta(seconds=1), original=base)
        with pytest.raises(InvalidRecord):
            enrollment.post(c, cashier, other, issuer, "R0", 10000, TIME, original=base)
        result, hold = enrollment.post(c, cashier, case, issuer, "R1", 10000, TIME, original=base, reserve=True)
        assert result == "reserve"
        assert enrollment.post(c, cashier, case, issuer, "R1", 10000, TIME, original=base) == ("conflict", None)
        with pytest.raises(InvalidRecord):
            enrollment.resolve_refund(c, cashier, case, base, accept=accept, occurred=TIME)
        assert enrollment.post(c, cashier, case, issuer, "R1", 10000, TIME,
                               original=base, reserve=True) == ("reuse", hold)
        assert summary(c, d)[0].net == 50000

    def refund(n):
        with engine.begin() as c:
            try:
                return enrollment.post(c, cashier, case, issuer, f"R{n}", 30000, TIME, original=base)[0]
            except InvalidRecord as error:
                return str(error)

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(refund, [2, 3])) == ["accept", "refund limit"]
    with engine.begin() as c:
        assert summary(c, d)[0].net == 20000
        with pytest.raises(InvalidRecord, match="refund limit"):
            enrollment.post(c, cashier, case, issuer, "R4", 10001, TIME, original=base)
        with pytest.raises(InvalidRecord):
            enrollment.resolve_refund(c, cashier, other, hold, accept=accept, occurred=TIME)
        with pytest.raises(InvalidRecord):
            enrollment.resolve_refund(c, actor(d, "admissions", [case]), case, hold,
                                      accept=accept, occurred=TIME)
        with pytest.raises(InvalidRecord):
            enrollment.resolve_refund(c, cashier, case, hold, accept=accept, occurred=TIME + timedelta(days=1))

    # Simulate a lost transaction after writing the decision and any receipt.
    with pytest.raises(RuntimeError, match="stop before commit"):
        with engine.begin() as c:
            enrollment.resolve_refund(c, cashier, case, hold, accept=accept, occurred=TIME)
            raise RuntimeError("stop before commit")

    def resolve(_):
        with engine.begin() as c:
            return enrollment.resolve_refund(c, cashier, case, hold, accept=accept, occurred=TIME)

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(resolve, [1, 2])) == sorted(["accept" if accept else "release", "reuse"])
    with engine.begin() as c:
        remaining = 10000 if accept else 20000
        assert summary(c, d)[0].net == remaining
        with pytest.raises(InvalidRecord):
            enrollment.resolve_refund(c, cashier, case, hold, accept=not accept, occurred=TIME)
        with pytest.raises(InvalidRecord, match="refund limit"):
            enrollment.post(c, cashier, case, issuer, "R5", remaining + 1, TIME, original=base)
        assert enrollment.post(c, cashier, case, issuer, "R5", remaining, TIME, original=base)[0] == "accept"
        assert summary(c, d)[0].net == 0
        assert c.scalar(text("SELECT count(*) FROM p032_v1.ledger_entry WHERE voucher_id=:id"),
                        {"id": hold}) == int(accept)
