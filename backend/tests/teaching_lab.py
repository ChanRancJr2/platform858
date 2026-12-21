"""W13, W14, W15. Temporary PostgreSQL, synthetic students and loopback only."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from time import sleep
from uuid import UUID, uuid4

import psycopg
import pytest
from alembic import command
from evaluation_lab import (
    Browser,
    assessment_db,
    brief,
    database,
    deployed,
    desk_db,
    draft,
    engine,
    file,
    local,
    materials,
    migrated,
    plan,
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
from sqlalchemy.exc import IntegrityError
from teaching_seed import configure


@pytest.fixture(scope="module")
def teaching_db(assessment_db):
    with assessment_db.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
        db = c.connection.driver_connection
        sql = plan(command.upgrade, "0011:0012")
        with pytest.raises(psycopg.errors.DivisionByZero):
            db.execute(sql.replace("COMMIT;", "SELECT 1/0; COMMIT;"))
        db.execute("ROLLBACK")
        assert db.execute("SELECT to_regclass('p032_v1.grade_sign')").fetchone() == (None,)
        db.execute(sql)
        assert db.execute("""SELECT count(*),bool_and(convalidated) FROM pg_constraint
            WHERE connamespace='p032_v1'::regnamespace AND contype='f'""").fetchone() == (314, True)
    return assessment_db


@pytest.fixture
def teaching(teaching_db, room):
    with teaching_db.begin() as c:
        return configure(c, *room)


def view(b, role="alice"):
    res = b.get(role, "teaching")
    assert res.status_code == 200, (role, res.status_code)
    assert "no-store" in res.headers["cache-control"]
    data = res.json()
    b.csrf[role] = data["csrf"]
    return data["data"]


SPEC = {"topic": "overlap", "origin": True, "unit": True, "continuous": True, "a": 2, "b": 2, "t": 3}


def ask(b, role="alice", spec=None, guard=None, code=202, key=None):
    guard = guard or view(b, role)
    body = {k: guard[k] for k in ("membership", "control", "exam_revision", "phase")}
    return b.post(
        role, "sessions/" + guard["thread"] + "/questions", dict(body, problem=spec or SPEC), key, code
    )


def send(b, id, cursor=0, role="alice", member=1, code=200, key=None):
    return b.post(role, "answers/" + id + "/next", {"membership": member, "cursor": cursor}, key, code)


def segments(b, id, role="alice", member=1, cursor=0):
    return b.get(role, f"answers/{id}/segments?membership={member}&cursor={cursor}")


def teach(b, guard, action, code=200):
    return b.post(
        "coach",
        "sessions/" + guard["thread"] + "/" + action,
        {"expected_revision": guard["control"], "reason": "检查连续时间和宽度条件"},
        code=code,
    )


def test_study(teaching):
    desk, tokens, _ = teaching
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        assert desk.revision() == "0012"
        assert b.get("editor", "teaching").status_code == 404
        guard = view(b)
        assert guard["study"] and guard["practice"]["score"]["rate"] is None
        aid = ask(b)["resource_id"]
        assert not segments(b, aid).json()["parts"]
        send(b, aid)
        send(b, aid, 0, code=409)
        assert len(segments(b, aid).json()["parts"]) == 1
        send(b, aid, 1)
        record = segments(b, aid).json()
        assert (
            len(record["refs"]) == 2
            and "第 126 页" in record["parts"][0]
            and "第 128 页" in record["parts"][0]
        )
        assert (
            "推导" in record["parts"][1]
            and "[1,2]" in record["parts"][1]
            and "卷积值为 1" in record["parts"][1]
        )
        assert segments(b, aid, "bo").status_code == 404
        send(b, aid, role="bo", code=409)
        for spec, outcome in [
            ({"topic": "overlap"}, "clarify"),
            (dict(SPEC, claim=3), "teacher"),
            (dict(SPEC, unit=False), "teacher"),
            (dict(SPEC, a=1, b=3), "verified"),
        ]:
            q = ask(b, spec=spec)["resource_id"]
            send(b, q)
            assert segments(b, q).json()["outcome"] == outcome
        inbox = view(b, "coach")["learners"][0]["questions"]
        assert inbox[-1]["used"] == 2 and inbox[-1]["retrieved"] == 3
        teach(b, guard, "takeovers")
        assert not view(b)["history"][0]["more"]
        ask(b, guard=guard, code=409)
        send(b, q, 1, code=409)
        teach(b, view(b), "notes")
        assert view(b)["taken"] and view(b)["notes"]
        teach(b, view(b), "handbacks")
        send(b, q, 1, code=409)
        ask(b, guard=guard, code=409)
        send(b, ask(b)["resource_id"])
        print("AC18 teacher takeover, explicit return, stale segment denied, 3 retrieved 2 adopted")


def schedule(b, seconds=0, code=201):
    data = view(b, "instructor")
    now = datetime.now(UTC)
    roster = [u["student"] for u in data["learners"][:3]]
    body = {
        "students": roster,
        "start": (now + timedelta(seconds=seconds)).isoformat(),
        "due": (now + timedelta(minutes=40)).isoformat(),
        "release": (now + timedelta(minutes=50)).isoformat(),
        "questions": [{"code": "height", "scale": [3, 2]}, {"code": "plot", "scale": [5]}],
    }
    return b.post("instructor", "exams", body, code=code)


def close_exam(b):
    paper = view(b, "instructor")
    return b.post(
        "instructor",
        "exams/" + paper["exam"] + "/closures",
        {"expected_revision": 1, "version": paper["version"], "reason": "教师核实本次考试已结束，明确解除"},
    )


def enroll(b, name="甲同学", joined=False, code=200):
    row = next(i for i in view(b, "registrar")["learners"] if i["name"] == name)
    return b.post(
        "registrar",
        "teaching/enrollments",
        {"student": row["id"], "expected_revision": row["revision"], "reason": "学籍核验", "active": joined},
        code=code,
    )


def suspend(b, kind="v32-128", code=200):
    return b.post(
        "manager",
        "teaching/stops",
        {"code": kind, "expected_revision": 1, "reason": "图注订正或录像授权到期"},
        code=code,
    )


def replace_page(b):
    outcome = view(b, "instructor")["impact"]
    body = {
        "version": outcome["candidate"]["version"],
        "stop": outcome["stop"],
        "reason": "复算无误，将第二个宽度标为 b",
    }
    b.post("coach", "teaching/replacements", body, code=404)
    b.post("instructor", "teaching/replacements", body)
    return body


def material_path(guard, code, mode="preview"):
    page = next(p for p in guard["pages"] if p["code"] == code)
    return f"classes/{guard['class_id']}/materials/{page['version']}/{mode}?membership={guard['membership']}&permit={page['permit']}"


def test_exam_fence(teaching):
    desk, tokens, _ = teaching
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        schedule(b, seconds=3)
        guard = view(b)
        assert guard["phase"] == "upcoming"
        aid = ask(b, guard=guard)["resource_id"]
        key = str(uuid4())
        send(b, aid, key=key)
        for _ in range(40):
            if view(b)["phase"] == "exam":
                break
            sleep(0.12)
        state = view(b)
        assert not state["study"] and "history" not in state and "pages" not in state
        assert "practice" not in state and state["paper"]["questions"]
        assert b.get("alice", material_path(guard, "v32-126")).status_code == 404
        assert b.get("alice", "operations/current", key).status_code == 404
        send(b, aid, 0, key=key, code=404)
        send(b, aid, 1, code=409)
        ask(b, guard=guard, code=409)
        assert segments(b, aid).status_code == 404
        assert view(b, "dan")["phase"] == "outside"
        send(b, ask(b, "dan")["resource_id"], role="dan")
        teach(b, guard, "takeovers")
        teach(b, view(b), "handbacks", 409)
        close_exam(b)
        teach(b, view(b), "handbacks")
        send(b, aid, 1, code=409)
        assert len(segments(b, aid).json()["parts"]) == 1
        send(b, ask(b)["resource_id"])
        print("AC18 timed exam fence, old session, live segment, handback, nonparticipant allowed")


def test_correction_and_return(teaching):
    desk, tokens, _ = teaching
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        release(b, "课程讲义第 128 页")
        brief(b)
        _, article = draft(b, "XHS-A")
        [whole_page] = article["source"]["locations"]
        assert whole_page["page"] == 128 and set(whole_page) == {"id", "page", "region"}
        assert "复习页" not in str(article["source"])
        first = view(b)
        history = f"classes/{first['class_id']}/history?membership=1"
        pages = [material_path(first, "v32-126", mode) for mode in ("preview", "attachment", "page")]
        pages.extend([history, material_path(first, "v32-128"), material_path(first, "recording")])
        assert all(b.get("alice", p).status_code == 200 for p in pages)
        assert b.get("bo", pages[-2]).status_code == 200
        old = ask(b)["resource_id"]
        send(b, old)
        send(b, old, 1)
        other = ask(b, "bo")["resource_id"]
        send(b, other, role="bo")
        send(b, other, 1, role="bo")
        independent = ask(b, "bo", dict(SPEC, topic="shift"))["resource_id"]
        send(b, independent, role="bo")
        original = segments(b, independent, "bo").json()
        delayed = ask(b)["resource_id"]
        no_refs = ask(b, spec={"topic": "other"})["resource_id"]
        send(b, no_refs)
        enroll(b)
        # Confirm the other classroom still has a current grant for this same person.
        alice = next(st for st in desk.academy.students.values() if st.name == "甲同学")
        with desk.engine.begin() as c:
            local(c)
            assert c.scalar(text("""SELECT count(*) FROM identity_scope s JOIN identity_decision d
                ON (d.scope_id,d.rev)=(s.id,s.current_rev) JOIN scope_object x ON x.id=s.scope_key
                WHERE s.kind='member' AND x.kind='class' AND s.person_id=:who AND d.allowed
                 AND s.scope_key<>:original AND d.valid_from<=statement_timestamp()
                 AND (d.valid_until IS NULL OR d.valid_until>statement_timestamp())"""),
                {"who": alice.person, "original": desk.academy.id}) == 1
        assert all(b.get("alice", p).status_code == 404 for p in pages)
        assert segments(b, no_refs).status_code == 404
        send(b, delayed, code=409)
        suspend(b, "recording")
        assert b.get("bo", pages[-1]).status_code == 404 and b.get("bo", pages[-2]).status_code == 200
        suspend(b)
        suspend(b, code=409)
        assert b.read()["state"] == "blocked"
        assert b.get("bo", pages[-2]).status_code == 404
        assert segments(b, other, "bo").status_code == 404
        assert segments(b, independent, "bo").json() == original
        before = view(b, "coach")["impact"]
        assert set(before["answers"]) == {old, other} and before["unreleased"] == 1
        assert len(before["solutions"]) == 1 and before["publications"] == 1
        needs = ask(b, "bo")["resource_id"]
        send(b, needs, role="bo")
        assert segments(b, needs, "bo").json()["outcome"] == "teacher"
        fix = replace_page(b)
        schedule_without_a = view(b, "instructor")
        assert not schedule_without_a["learners"][0]["active"]
        for aid in (old, other):
            path = f"answers/{aid}/corrections"
            b.post("coach", path, fix)
            b.post("coach", path, fix, code=409)
        assert view(b) == {"member": False, "notice": True}
        assert view(b, "coach")["impact"]["corrected"] == 2
        assert "V3.3" in str(view(b, "bo")["history"])
        enroll(b, joined=True)
        assert all(b.get("alice", p).status_code == 404 for p in pages)
        current = view(b)
        assert current["membership"] == 3 and current["notice"] and len(current["history"]) == 2
        replacement = next(a for a in current["history"] if a["correction"])
        assert replacement["revision"] == 2 and "V3.3" in replacement["parts"][0]
        assert segments(b, old, member=3).status_code == 404
        assert not any(p["code"] in ("recording", "v32-128") for p in current["pages"])
        assert b.get("alice", material_path(current, "v32-126", "attachment")).status_code == 200
        send(b, delayed, member=3, code=409)
        b.post("alice", f"answers/{replacement['id']}/receipts", {"membership": 3})
        assert not view(b)["notice"]
        enroll(b)
        assert view(b) == {"member": False, "notice": False}
        print("AC12,19 affected answers and key and XHS-A, no false hit, denied old links, corrected v3.3")


def answer_body(state, values):
    paper = state["paper"]
    return {
        "membership": state["membership"],
        "version": paper["version"],
        "answers": [
            {"slot": p["slot"], "point": p["point"], "value": value}
            for p, value in zip(paper["points"], values, strict=True)
        ],
    }


def submit(b, role="alice", values=("0", "0", "平顶")):
    state = view(b, role)
    path = f"exam-attempts/{state['paper']['id']}/submissions"
    return b.post(role, path, answer_body(state, values), code=201)


def mark(slot, point, units, error):
    return {"slot": slot, "point": point, "units": units, "error": error, "reason": "对照交集和原始答卷"}


def grade_body(paper, row, marks, rev=0):
    return {
        "version": paper["version"],
        "receipt": row["receipt"]["id"],
        "marks": marks,
        "expected_revision": rev,
        "reason": "按题卷量表逐项复算",
    }


def grade(b, index=0, key=None, code=200):
    teacher = view(b, "instructor")
    row = teacher["learners"][index]
    marks = (
        [mark(1, 1, 0, "overlap"), mark(1, 2, 0, "piece"), mark(2, 1, 5, None)]
        if not index
        else [mark(1, 1, 3, None), mark(1, 2, 2, None), mark(2, 1, 0, "plot")]
    )
    body = grade_body(teacher, row, marks)
    return b.post("instructor", "submissions/" + body["receipt"] + "/grades", body, key, code)


def release_body(row, index=0):
    proposal = row["suggestions"][index]
    return {
        "receipt": row["receipt"]["id"],
        "sign": row["grades"][-1]["id"],
        "student": row["student"],
        **{k: proposal[k] for k in ("slot", "point", "error")},
        "approved": True,
        "questions": [q["id"] for q in proposal["choices"][:3]],
        "reason": "逐人核准重叠区间与题目",
    }


def practice_post(b, index, action="answers", code=200, key=None, **extra):
    current = view(b)
    item = current["practice"]["items"][index]
    body = {
        "membership": current["membership"],
        "control": current["control"],
        "expected_revision": item["revision"],
        **extra,
    }
    return b.post("alice", "practices/" + item["id"] + "/" + action, body, key, code)


def judge(b, index, correct, key=None, code=200):
    row = view(b, "instructor")["learners"][0]
    item = row["practice"]["items"][index]
    return b.post(
        "instructor",
        "practices/" + item["id"] + "/decisions",
        {
            "student": row["student"],
            "first": item["first"],
            "correct": correct,
            "reason": "核对首答和题目依据",
            "expected_revision": len(item["decisions"]),
        },
        key,
        code,
    )


def dispute(b, revision, units, error):
    row = view(b)["paper"]
    sign = row["grades"][-1]
    body = {"receipt": row["receipt"]["id"], "slot": 1, "point": 1, "reason": "复核区间端点", "membership": 1}
    path = "grades/" + sign["id"]
    result = b.post("alice", path + "/appeals", body)
    b.post("alice", path + "/appeals", body, code=409)
    b.post("bo", path + "/appeals", body, code=409)
    teacher = view(b, "moderator")
    row = teacher["learners"][0]
    assert len(teacher["learners"]) == 1
    change = grade_body(teacher, row, [mark(1, 1, units, error)], revision)
    change["appeal"] = result["resource_id"]
    b.post("instructor", path + "/revisions", change, code=404)
    b.post("moderator", path + "/revisions", dict(change, marks=[mark(2, 1, 3, "plot")]), code=409)
    key = str(uuid4())
    resp = b.post("moderator", path + "/revisions", change, key)
    assert b.post("moderator", path + "/revisions", change, key)["operation_id"] == resp["operation_id"]
    b.post("moderator", path + "/revisions", change, code=409)


def test_submission_and_signing(teaching):
    desk, tokens, _ = teaching
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        schedule(b)
        state = view(b)
        path = f"exam-attempts/{state['paper']['id']}/"
        assert b.get("alice", path + "receipt").json() == {"receipt": None, "accepting": True}
        assert b.get("dan", path + "receipt").status_code == 404
        data = answer_body(state, ("0", "0", "平顶"))
        key = str(uuid4())
        b.post("instructor", path + "submissions", data, code=404)
        b.post("dan", path + "submissions", data, code=409)
        b.post("alice", path + "submissions", dict(data, answers=data["answers"][:-1]), code=409)
        with ThreadPoolExecutor(2) as workers:
            replies = list(
                workers.map(lambda _: b.post("alice", path + "submissions", data, key, 201), range(2))
            )
        assert sorted(r["replayed"] for r in replies) == [False, True]
        receipt = b.get("alice", path + "receipt").json()["receipt"]
        assert set(receipt) == {"id", "at", "receipt"} and receipt["id"] == replies[0]["resource_id"]
        assert b.post("alice", path + "submissions", data, code=201)["resource_id"] == receipt["id"]
        other = answer_body(state, ("1", "0", "平顶"))
        b.post("alice", path + "submissions", other, key, 422)
        b.post("alice", path + "submissions", other, code=409)
        submit(b, "bo", ("[1,2]", "1", "三角形"))
        late = answer_body(view(b, "chen"), ("1", "0", "1"))
        close_exam(b)
        b.post("chen", path + "submissions", late, code=409)
        check = view(b, "instructor")
        assert len(check["learners"]) == 3 and not check["learners"][2]["receipt"]
        missing = check["learners"][2]["student"]
        for n, status in enumerate(("unknown", "delivered")):
            b.post(
                "instructor",
                "teaching/notices/" + missing,
                {"expected_revision": n, "status": status, "reason": "按原通知检查送达"},
            )
        proposal = "submissions/" + receipt["id"] + "/candidates"
        b.post("instructor", proposal, {"version": check["version"]})
        bad = grade_body(
            check, check["learners"][0], [mark(1, 1, 4, None), mark(1, 2, 0, "piece"), mark(2, 1, 5, None)]
        )
        b.post("instructor", "submissions/" + receipt["id"] + "/grades", bad, code=409)
        grade(b)
        grade(b, code=409)
        grade(b, 1)
        b.post(
            "instructor",
            "submissions/" + check["learners"][1]["receipt"]["id"] + "/candidates",
            {"version": check["version"]},
        )
        a, bo, chen = view(b, "instructor")["learners"]
        assert a["grades"][0]["total"] == bo["grades"][0]["total"] == 5
        assert a["suggestions"][0]["error"] == "overlap" and bo["suggestions"][0]["error"] == "plot"
        assert not a["candidate"]["late"] and bo["candidate"]["late"] and chen["notice"] == "delivered"
        assert not view(b, "bo")["practice"]["items"]
        assert b.get("alice", path + "receipt").json()["receipt"] == receipt
        with desk.engine.begin() as c:
            local(c)
            assert (
                c.scalar(
                    text("SELECT count(*) FROM paper_receipt WHERE exam_id=:id"), {"id": desk.academy.exam}
                )
                == 2
            )
            assert (
                c.scalar(
                    text("""SELECT count(*) FROM paper_receipt p JOIN duty_receipt d ON d.duty_id=p.duty_id
                 WHERE p.exam_id=:id"""),
                    {"id": desk.academy.exam},
                )
                == 2
            )
            with pytest.raises(IntegrityError), c.begin_nested():
                c.execute(
                    text("UPDATE grade_item SET decision_id=:other WHERE sign_id=:id"),
                    {
                        "id": UUID(a["grades"][0]["id"]),
                        "other": UUID(bo["grades"][0]["points"][0]["decision"]),
                    },
                )
        print(
            "AC20 same key concurrent submit, one per learner, delivery checked, equal totals different errors, late rubric"
        )


def assigned(b):
    schedule(b)
    submit(b)
    close_exam(b)
    grade(b)
    who = view(b, "instructor")["learners"][0]
    body = release_body(who)
    b.post("coach", "remedial-assignments", body, code=404)
    b.post("instructor", "remedial-assignments", dict(body, questions=body["questions"][:1] * 2), code=409)
    key = str(uuid4())
    b.post("instructor", "remedial-assignments", body, key, 201)
    assert b.post("instructor", "remedial-assignments", body, key, 201)["replayed"]
    b.post("instructor", "remedial-assignments", body, code=409)
    assert len(view(b)["practice"]["items"]) == 3 and not view(b, "bo")["practice"]["items"]
    return body


def test_practice_loop(teaching):
    desk, tokens, _ = teaching
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        original = assigned(b)
        practice_post(b, 0, kind="first", value="1")
        practice_post(b, 0, kind="first", value="1", code=409)
        practice_post(b, 1, kind="first", value="0")
        practice_post(b, 1, kind="correction", value="2")
        practice_post(b, 2, "hints", tier=1)
        unknown = view(b)["practice"]["score"]
        assert unknown["unknown"] == 1 and unknown["rate"] is None
        practice_post(b, 2, kind="first", value="3", code=409)
        practice_post(b, 2, "exposures")
        practice_post(b, 2, "hints", tier=2)
        practice_post(b, 2, "exposures")
        practice_post(b, 2, kind="first", value="3")
        judge(b, 0, True)
        judge(b, 1, False)
        judge(b, 2, True)
        before = view(b)
        score = before["practice"]["score"]
        assert (score["correct"], score["eligible"], score["seen"], score["unknown"], score["rate"]) == (
            1,
            2,
            1,
            0,
            0.5,
        )
        assert before["practice"]["items"][1]["answers"] == ["0", "2"]
        assert view(b, "instructor")["learners"][0]["practice"]["score"]["rate"] == 0.5
        practice_post(b, 0, "hints", tier=1)
        assert view(b)["practice"]["score"]["rate"] == 0 and score["rate"] == 0.5
        practice_post(b, 0, "exposures")
        judge(b, 1, True)
        assert view(b)["practice"]["score"]["rate"] == 1
        judge(b, 1, False)
        assert view(b)["practice"]["items"][1]["decisions"] == [False, True, False]
        practice_post(b, 1, "hints", tier=1)
        practice_post(b, 1, "exposures")
        assert view(b)["practice"]["score"]["rate"] is None
        dispute(b, 1, 3, None)
        assert not any(i["valid"] for i in view(b)["practice"]["items"])
        dispute(b, 2, 1, "overlap")
        after = view(b)
        assert [g["total"] for g in after["paper"]["grades"]] == [5, 8, 6]
        assert len({g["points"][0]["decision"] for g in after["paper"]["grades"]}) == 3
        for n in (1, 2):
            assert len({g["points"][n]["decision"] for g in after["paper"]["grades"]}) == 1
        assert len(after["practice"]["items"]) == 3 and after["practice"]["items"][1]["answers"] == ["0", "2"]
        b.post("instructor", "remedial-assignments", original, code=409)
        staff = view(b, "instructor")["learners"][0]
        assert [p["error"] for p in staff["suggestions"]] == ["piece"]
        decline = dict(release_body(staff), approved=False, questions=[], reason="教师拒绝本轮题目")
        b.post("instructor", "remedial-assignments", decline, code=201)
        assert len(view(b)["practice"]["items"]) == 3
        print(
            "AC20 two appeals 5/8/6, unchanged points retained, three tasks, unknown, independent 1/2, then null"
        )


def test_receipt_rollback_and_restore(teaching, monkeypatch):
    from app import academy
    from app.impact import InvalidRecord

    desk, tokens, _ = teaching
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        schedule(b)
        submit(b)
        close_exam(b)
        key = str(uuid4())

        def fail(*args, **kwargs):
            raise InvalidRecord("induced receipt failure")

        with monkeypatch.context() as fault:
            fault.setattr(academy, "acknowledge", fail)
            grade(b, key=key, code=409)
        assert b.get("instructor", "operations/current", key).status_code == 404
        assert not view(b)["paper"]["grades"]
        result = grade(b, key=key)
        previous = view(b)["paper"]
        with desk.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            db = c.connection.driver_connection
            db.execute(plan(command.downgrade, "0012:0011"))
            assert desk.revision() is None
            assert client.get("/api/v1/health/ready").status_code == 503
            with pytest.raises(psycopg.errors.RaiseException, match="held teaching"):
                db.execute(plan(command.upgrade, "0011:0012"))
            db.execute("ROLLBACK")
            db.execute(plan(command.upgrade, "0011:0012", "restore=held"))
        assert desk.revision() == "0012" and view(b)["paper"] == previous
        assert grade(b, key=key)["operation_id"] == result["operation_id"]
        print(
            "0012 FK 314, induced signature failure rolled back, 18 tables held and restored, same operation"
        )


@pytest.mark.parametrize("channel", ["chrome", "msedge"])
def test_study_ui(teaching, channel):
    desk, tokens, _ = teaching
    with serve(desk=desk) as client:
        scenario(
            client, tokens, channel, "teaching", ["alice", "coach", "registrar", "instructor", "manager"]
        )
        state = view(Browser(client, tokens))
        assert state["membership"] == 3 and not state["taken"] and not state["notice"]
        assert len(state["history"]) == 2 and any(h["revision"] == 2 for h in state["history"])


@pytest.mark.parametrize("channel", ["chrome", "msedge"])
def test_exam_ui(teaching, channel):
    desk, tokens, _ = teaching
    with serve(desk=desk) as client:
        scenario(client, tokens, channel, "exam", ["instructor", "alice", "bo", "moderator"])
        state = view(Browser(client, tokens))
        assert [g["total"] for g in state["paper"]["grades"]] == [7, 8]
        assert len(state["practice"]["items"]) == 3


def test_combined_readiness(teaching):
    import secrets
    from types import SimpleNamespace

    from app.admissions_api import DraftAccess
    from app.campaign_api import CampaignAccess
    from app.impact_api import ImpactAccess
    from app.learning_api import LearningAccess
    from app.reports import Series

    desk, tokens, _ = teaching
    sid = next(iter(desk.academy.students))
    org = desk.org
    # Probes only. Exercise the strictest old indexed + gateway compatibility path.
    series = Series(uuid4(), org, sid, desk.group, desk.environment, "卷积", datetime.now(UTC))
    access = LearningAccess(desk.engine, series, "student", uuid4())
    campaign = CampaignAccess(desk.engine, org, desk.group, uuid4(), desk.plan)
    drafts = DraftAccess(
        desk.engine, SimpleNamespace(brief=SimpleNamespace(index=object(), gateway=True)), ""
    )
    impact = ImpactAccess(desk.engine, org, secrets.token_urlsafe(32))
    assert impact.revision() == "0012"
    with serve(desk=desk, access=access, campaign=campaign, drafts=drafts) as client:
        b = Browser(client, tokens)
        health = client.get("/api/v1/health/ready")
        assert health.status_code == 200 and health.json()["revision"] == "0012"
        guard = view(b)
        bad = ask(b, spec={"topic": "sensitive-example"}, code=422)
        assert bad == {"detail": "invalid teaching request"}
        schedule(b)
        ask(b, guard=guard, code=409)
        with desk.engine.begin() as c:
            local(c)
            audit = c.execute(
                text("""SELECT e.issuer,d.body FROM audit_record a JOIN evidence e ON e.id=a.proof_ref
             JOIN desk_document d ON d.version_id=e.digest::uuid
             WHERE a.subject_ref=:id AND a.action_key='teaching.denied.ask' AND e.kind='class_control'"""),
                {"id": desk.academy.id},
            ).one()
            assert audit.issuer == "06" and audit.body["phase"] == "exam" and "problem" not in audit.body
            assert not c.scalar(
                text("SELECT count(*) FROM tutor_question WHERE thread_id=:id"), {"id": UUID(guard["thread"])}
            )
        print("0012 combined readiness, privacy-safe failure, blocked question with control evidence")


def test_delayed_disclosure_and_video(teaching):
    from app.snapshots import COOKIE

    desk, tokens, _ = teaching
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        before = view(b)
        path = "/api/v1/" + material_path(before, "recording", "stream")
        headers = {"cookie": COOKIE + "=" + tokens["alice"], "range": "bytes=0-23"}
        clip = desk.academy.lessons["recording"].clip
        video = client.get(path, headers=headers)
        if clip:
            assert (
                video.status_code == 206
                and video.content == clip[:24]
                and "no-store" in video.headers["cache-control"]
            )
        else:
            assert video.status_code == 404
        suspend(b, "recording")
        assert client.get(path, headers=headers).status_code == 404
        assert b.get("alice", material_path(before, "v32-126")).status_code == 200
        aid = ask(b)["resource_id"]
        send(b, aid)
        schedule(b)
        suspend(b)
        fix = replace_page(b)
        corrected = b.post("coach", f"answers/{aid}/corrections", fix)["resource_id"]
        assert not view(b)["notice"] and "history" not in view(b)
        assert segments(b, corrected).status_code == 404
        b.post("alice", f"answers/{corrected}/receipts", {"membership": 1}, code=409)
        close_exam(b)
        assert view(b)["notice"]
        new = segments(b, corrected).json()
        assert len(new["parts"]) == 1 and not new["more"] and "V3.3" in new["parts"][0]
        send(b, corrected, 1, code=409)
        send(b, aid, 1, code=409)
        b.post("alice", f"answers/{corrected}/receipts", {"membership": 1})
        assert view(b, "coach")["impact"]["notified"] == 1
        print("AC19 delayed notice, prior partial answer never completed, media range withdrawn", bool(clip))


def test_fix_suspends_proposals_until_review(teaching):
    desk, tokens, _ = teaching
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        schedule(b)
        rid = submit(b)["resource_id"]
        close_exam(b)
        target = f"submissions/{rid}/candidates"
        body = {"version": view(b, "instructor")["version"]}
        original = b.post("instructor", target, body)
        suspend(b)
        frozen = view(b, "instructor")["learners"][0]
        assert frozen["blocked"] and not frozen.get("candidate")
        b.post("instructor", target, body, code=409)
        grade(b, code=409)
        replace_page(b)
        assert not view(b, "instructor")["learners"][0].get("candidate")
        replacement = b.post("instructor", target, body)
        assert replacement["resource_id"] != original["resource_id"] and replacement["revision"] == 2
        grade(b)
        print("AC12 stale rubric hidden, candidate and signature locked pending reviewed solution")


def test_first_hint_race_and_rejoin(teaching):
    desk, tokens, _ = teaching
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        assigned(b)
        current = view(b)
        item = current["practice"]["items"][0]
        path = "practices/" + item["id"] + "/"
        request = {"membership": current["membership"], "control": current["control"], "expected_revision": 0}
        args = [("answers", dict(request, kind="first", value="1")), ("hints", dict(request, tier=1))]
        with ThreadPoolExecutor(2) as workers:
            out = list(workers.map(lambda a: b.post("alice", path + a[0], a[1], code=(200, 409)), args))
        assert sorted(out) == [200, 409]
        if out[0] == 200:
            practice_post(b, 0, "hints", tier=1)
        assert view(b)["practice"]["score"]["unknown"] == 1
        practice_post(b, 0, "exposures")
        if out[0] != 200:
            practice_post(b, 0, kind="first", value="1")
        judge(b, 0, True)
        now = view(b)
        assert now["practice"]["score"]["eligible"] == 0
        teach(b, now, "takeovers")
        practice_post(b, 1, "hints", tier=1, code=409)
        teach(b, view(b), "handbacks")
        b.post(
            "alice",
            path + "answers",
            dict(request, expected_revision=3, kind="correction", value="2"),
            code=409,
        )
        enroll(b)
        assert "practice" not in view(b)
        enroll(b, joined=True)
        state = view(b)
        assert not any(i["valid"] for i in state["practice"]["items"])
        practice_post(b, 0, kind="correction", value="2", code=409)
        print("AC20 hint vs first answer, stale control, class re-entry did not revive assignments")


def test_time_based_release_without_teacher(teaching):
    desk, tokens, _ = teaching
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        roster = view(b, "instructor")["learners"]
        now = datetime.now(UTC)
        payload = {
            "students": [roster[0]["student"]],
            "start": (now - timedelta(seconds=3)).isoformat(),
            "due": (now + timedelta(seconds=2)).isoformat(),
            "release": (now + timedelta(seconds=5)).isoformat(),
            "questions": [{"code": "shift", "scale": [4]}],
        }
        b.post("instructor", "exams", dict(payload, students=payload["students"] * 2), code=409)
        b.post("instructor", "exams", dict(payload, release=payload["start"]), code=409)
        b.post("instructor", "exams", payload, code=201)
        current = view(b)
        assert current["phase"] == "exam" and not current["study"]
        for target in ("holding", "closed"):
            for _ in range(45):
                current = view(b)
                if current["phase"] == target:
                    break
                sleep(0.12)
            assert current["phase"] == target and current["study"] == (target == "closed")
            assert not current["paper"].get("questions")
        assert view(b, "bo")["phase"] == "outside"
        print("AC18 submit closed before self-study resumed, automatic timed release")

@pytest.mark.parametrize("seconds", [300, 0])
def test_review_cannot_open_an_unassigned_paper(teaching, seconds):
    """W15 is an appeal queue, never an alternate paper preview."""
    desk, tokens, _ = teaching
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        schedule(b, seconds)
        assert view(b, "instructor")["questions"]
        queue = view(b, "moderator")
        assert not queue.get("learners")
        assert set(queue) <= {"learners"}, "empty appeal queue disclosed exam fields"


def test_review_shows_only_disputed_answers_and_expires(teaching):
    desk, tokens, _ = teaching
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        schedule(b)
        submit(b, values=("0", "private-second-response", "private-other-question"))
        close_exam(b)
        grade(b)
        paper = view(b)["paper"]
        sign = paper["grades"][-1]
        body = {"receipt": paper["receipt"]["id"], "slot": 1, "point": 1,
                "reason": "复核第一评分点", "membership": 1}
        path = "grades/" + sign["id"]
        appeal = b.post("alice", path + "/appeals", body)
        queue = view(b, "moderator")
        [row] = queue["learners"]
        assert [q["slot"] for q in queue["questions"]] == [1]
        assert [(p["slot"], p["point"]) for p in queue["points"]] == [(1, 1)]
        assert [v["value"] for v in row["answers"]] == ["0"]
        assert [p["decision"] for p in row["grades"][0]["points"]] == [sign["points"][0]["decision"]]
        assert "private-" not in repr(queue)
        change = grade_body(queue, row, [mark(1, 1, 1, "overlap")], 1)
        b.post("moderator", path + "/revisions", dict(change, appeal=appeal["resource_id"]))
        assert set(view(b, "moderator")) <= {"learners"}
        original = view(b, "instructor")["learners"][0]
        assert len(original["answers"]) == 3 and len(original["grades"][-1]["points"]) == 3


def test_deadline_during_submission_is_atomic(teaching, monkeypatch):
    """The first paper survives, a second learner cannot slip past the deadline while writing."""
    from app import academy

    desk, tokens, _ = teaching
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        roster = view(b, "instructor")["learners"]
        with desk.engine.connect() as c:
            now = academy.clock(c)
        due = now + timedelta(seconds=3)
        payload = {"students": [u["student"] for u in roster[:2]],
                   "start": (now - timedelta(seconds=3)).isoformat(), "due": due.isoformat(),
                   "release": (due + timedelta(minutes=2)).isoformat(),
                   "questions": [{"code": "shift", "scale": [4]}]}
        b.post("instructor", "exams", payload, code=201)
        original = submit(b, values=("1",))
        before = view(b, "bo")
        path = f"exam-attempts/{before['paper']['id']}/"
        key = str(uuid4())
        real = academy.assignment
        called = []

        def delayed(c, *args, **kwargs):
            job = real(c, *args, **kwargs)
            called.append(job)
            c.execute(text("SELECT pg_sleep(greatest(0,extract(epoch FROM (:due - clock_timestamp()))))"),
                      {"due": due})
            return job

        with monkeypatch.context() as slow:
            slow.setattr(academy, "assignment", delayed)
            b.post("bo", path + "submissions", answer_body(before, ("2",)), key, code=409)
        assert len(called) == 1
        assert b.get("bo", path + "receipt").json() == {"receipt": None, "accepting": False}
        assert b.get("bo", "operations/current", key).status_code == 404
        assert b.get("alice", path + "receipt").json()["receipt"]["id"] == original["resource_id"]
        with desk.engine.begin() as c:
            local(c)
            assert c.scalar(text("SELECT count(*) FROM paper_receipt WHERE exam_id=:id"),
                            {"id": desk.academy.exam}) == 1
            assert c.scalar(text("SELECT count(*) FROM duty WHERE id=:id"), {"id": called[0]}) == 0

def test_two_appeals_do_not_expand_each_others_evidence(teaching):
    desk, tokens, _ = teaching
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        schedule(b)
        submit(b, "alice", ("first-A", "secret-A12", "secret-A21"))
        submit(b, "bo", ("secret-B11", "secret-B12", "second-B"))
        close_exam(b)
        grade(b)
        grade(b, 1)
        pending = {}
        for learner, slot in (("alice", 1), ("bo", 2)):
            detail = view(b, learner)["paper"]
            sign = detail["grades"][-1]
            body = {"receipt": detail["receipt"]["id"], "slot": slot, "point": 1,
                    "reason": "申请复核本人的争议点", "membership": 1}
            path = "grades/" + sign["id"]
            appeal = b.post(learner, path + "/appeals", body)
            pending[slot] = (path, appeal["resource_id"])
        queue = view(b, "moderator")
        assert "secret-" not in repr(queue)
        assert {(p["slot"], p["point"]) for p in queue["points"]} == {(1, 1), (2, 1)}
        assert len(queue["learners"]) == 2
        for row in queue["learners"]:
            slot = row["pending"]["slot"]
            assert row["pending"]["id"] == pending[slot][1]
            assert [a["value"] for a in row["answers"]] == [{1: "first-A", 2: "second-B"}[slot]]
            for sign in row["grades"]:
                assert [(p["slot"], p["point"]) for p in sign["points"]] == [(slot, 1)]
        first = next(r for r in queue["learners"] if r["pending"]["slot"] == 1)
        change = grade_body(queue, first, [mark(1, 1, 1, "overlap")], 1)
        b.post("moderator", pending[1][0] + "/revisions", dict(change, appeal=pending[2][1]), code=409)
        b.post("moderator", pending[1][0] + "/revisions", dict(change, appeal=pending[1][1]))
        left = view(b, "moderator")
        assert "first-A" not in repr(left) and "secret-" not in repr(left)
        assert [r["pending"]["id"] for r in left["learners"]] == [pending[2][1]]
        assert [q["slot"] for q in left["questions"]] == [2]
