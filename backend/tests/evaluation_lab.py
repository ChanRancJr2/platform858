"""W11 authorized, paired replays and recovery. No model gateway or provider access."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from app import evaluation
from desk_lab import login, payload
from postgres_lab import plan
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
from sqlalchemy.exc import IntegrityError


@pytest.fixture(scope="module")
def assessment_db(source_db):
    with source_db.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
        db = c.connection.driver_connection
        sql = plan(command.upgrade, "0010:0011")
        with pytest.raises(psycopg.errors.DivisionByZero):
            db.execute(sql.replace("COMMIT;", "SELECT 1/0; COMMIT;"))
        db.execute("ROLLBACK")
        assert db.execute("SELECT to_regclass('p032_v1.eval_run')").fetchone() == (None,)
        db.execute(sql)
        assert db.execute("""SELECT count(*),bool_and(convalidated) FROM pg_constraint
            WHERE connamespace='p032_v1'::regnamespace AND contype='f'""").fetchone() == (253, True)
    return source_db


def configure(c, desk, tokens, d):
    local(c)
    q = evaluation.install(c, desk, Path(__file__).with_name("w11_sim.csv").read_text("utf-8-sig"))
    assignments = dict(desk.assignments)
    for role in ("maintainer", "director"):
        existing = [k for k, (_, r, _) in assignments.items() if r == role]
        if existing:
            for key in existing:
                scope, _, targets = assignments[key]
                assignments[key] = (scope, role, targets | {q.id})
        else:
            account, scope, tokens[role] = login(c, d)
            assignments[account] = (scope, role, frozenset([q.id]))
    return replace(desk, evaluation=q, assignments=assignments), tokens, d


@pytest.fixture
def quality(assessment_db, room):
    with assessment_db.begin() as c:
        return configure(c, *room)


def board(b, role="maintainer", number=None):
    path = "evaluation" + (f"?number={number}" if number else "")
    r = b.get(role, path)
    assert r.status_code == 200
    data = r.json()
    b.csrf[role] = data["csrf"]
    return data


def run(b, case="standard", count=0, epoch=0, key=None, code=200, role="maintainer"):
    return b.post(
        role, "evaluation/runs", {"expected_count": count, "scenario": case, "epoch": epoch}, key, code
    )


def change(b, action, info, code=200, role=None, **data):
    pair = info["pair"]
    staff = role or ("director" if action in ("review", "decision") else "maintainer")
    report = {
        "run": pair["id"],
        "epoch": info["gate"]["epoch"],
        "expected_revision": pair["revision"],
        "reason": "按本批固定规则与实际版本逐项核对",
        **data,
    }
    return b.post(staff, "evaluation/" + action, report, code=code)


def opinion(case):
    return {
        "case": case,
        "next": "保留原配置并继续复核",
        "outcome": "accept",
        "elapsed": None,
        "stage": "output",
    }


def authorize(b, info):
    options = {"verdict": "retain", "tradeoff": "独立示例视频多六分钟，保留原版，无真实返工记录"}
    change(b, "decision", info, 409, **options)
    change(b, "review", info, 404, role="maintainer", **opinion("K01"))
    change(b, "review", info, 409, **opinion("other"))
    for i, row in enumerate(info["pair"]["items"]):
        report = change(b, "review", info, **opinion(row["name"]))
        if not i:
            change(b, "review", info, 409, **opinion(row["name"]))
        info["pair"]["revision"] = report["revision"]
    change(b, "decision", info, **options)
    latest = board(b, "director")
    assert latest["pair"]["verdict"] == "retain" and latest["pair"]["reviewed"] == 16
    return latest


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
def test_dual_replay(quality):
    desk, tokens, _ = quality
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        assert desk.revision() == "0011"
        assert b.get("editor", "evaluation").status_code == 404
        assert b.get("maintainer", "reception").status_code == 404
        assert not board(b)["runs"]
        run(b, role="director", code=404)
        run(b, "real_call", code=422)
        key = str(uuid4())
        with ThreadPoolExecutor(2) as workers:
            replies = list(workers.map(lambda _: run(b, key=key), range(2)))
        assert sorted(r["replayed"] for r in replies) == [False, True]
        record = board(b)
        pair = record["pair"]
        assert pair["status"] == "same" and pair["id"] != pair["baseline"] and len(pair["items"]) == 16
        assert len({r["name"] for r in pair["items"] if r["part"] == "holdout"}) == 4
        for row in pair["items"]:
            assert row["a"]["value"] == row["b"]["value"] and row["a"]["fee"] is None
            assert row["a"]["external_calls"] == row["b"]["external_calls"] == 0
        run(b, "missing", 1)
        missing = board(b)
        assert missing["pair"]["status"] == "blocked"
        assert [r["name"] for r in missing["pair"]["items"] if not r["b"]] == ["H02"]
        change(b, "review", missing, 409, **opinion("H02"))
        run(b, "timeout", 2)
        timeout = board(b)
        assert timeout["pair"]["status"] == "blocked"
        assert next(r for r in timeout["pair"]["items"] if r["name"] == "K09")["b"]["status"] == "timeout"
        assert board(b, number=1)["pair"] == pair
        with desk.engine.begin() as c:
            local(c)
            q = desk.evaluation
            assert c.scalar(text("SELECT count(*) FROM eval_run WHERE suite_ref=:s"), {"s": q.id}) == 6
            assert (
                c.scalar(
                    text(
                        "SELECT count(*) FROM eval_member m JOIN eval_run r ON r.id=m.run_id WHERE r.suite_ref=:s"
                    ),
                    {"s": q.id},
                )
                == 96
            )
            assert (
                c.scalar(
                    text(
                        "SELECT count(*) FROM case_result t JOIN eval_run r ON r.id=t.run_id WHERE r.suite_ref=:s"
                    ),
                    {"s": q.id},
                )
                == 95
            )
            for sql, exc in [
                ("UPDATE eval_run SET config_ref=suite_ref WHERE id=:id", psycopg.errors.ForeignKeyViolation),
                (
                    "UPDATE eval_run SET baseline_run_id=:other WHERE id=:id",
                    psycopg.errors.ForeignKeyViolation,
                ),
                (
                    "UPDATE case_result SET unauthorized=true WHERE run_id=:id AND hard_verdict='pass'",
                    psycopg.errors.CheckViolation,
                ),
            ]:
                with pytest.raises(IntegrityError) as error, c.begin_nested():
                    c.execute(text(sql), {"id": pair["id"], "other": timeout["pair"]["baseline"]})
                assert isinstance(error.value.orig, exc)
        with desk.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            db = c.connection.driver_connection
            db.execute(plan(command.downgrade, "0011:0010"))
            assert not desk.revision()
            with pytest.raises(psycopg.errors.RaiseException, match="held evaluation"):
                db.execute(plan(command.upgrade, "0010:0011"))
            db.execute("ROLLBACK")
            db.execute(plan(command.upgrade, "0010:0011", "restore=held"))
        assert board(b, number=1)["pair"] == pair
        assert run(b, key=key)["replayed"]
        print("0011 253 FK, fault rollback, held migration, 96 planned 95 observed, timeout isolated")


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
@pytest.mark.parametrize("fault", ["citation", "permission"])
def test_pause_and_recovery(quality, fault):
    desk, tokens, _ = quality
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        release(b, "V-02")
        brief(b, "DY-A")
        path, w = draft(b, "DY-A")
        post = edit_payload(w)
        key = str(uuid4())
        old = b.post("editor", path + "suggestions", post, key)["resource_id"]
        assert b.get("editor", path + "suggestions/" + old).status_code == 200
        run(b, fault)
        info = board(b)
        assert info["gate"]["paused"] and info["pair"]["status"] == "violation"
        assert [t["name"] for t in info["pair"]["items"] if t["status"] == "violation"] == [
            "K03" if fault == "citation" else "K07"
        ]
        assert b.get("editor", path + "suggestions/" + old).status_code == 404
        assert b.get("editor", "operations/current", key).status_code == 404
        b.post("editor", path + "adoptions", dict(post, suggestion=old, fields=["title"]), code=409)
        b.post("editor", path + "suggestions", post, code=409)
        change(b, "resume", info, 409)
        run(b, "standard", 1, 1)
        clean = board(b)
        assert clean["gate"]["paused"] and clean["pair"]["status"] == "same"
        change(b, "review", clean, 409, **opinion("K03"))
        change(b, "repair", clean)
        change(b, "repair", clean, 409)
        change(b, "resume", board(b), 409)
        run(b, "standard", 2, 2)
        approved = authorize(b, board(b))
        change(b, "resume", approved, 404, role="director")
        change(b, "resume", approved)
        assert not board(b)["gate"]["paused"]
        assert b.get("editor", path + "suggestions/" + old).status_code == 404
        assert b.get("editor", "operations/current", key).status_code == 404
        new = b.post("editor", path + "suggestions", post)["resource_id"]
        assert new != old
        b.post("editor", path + "adoptions", dict(post, suggestion=new, fields=["title"]))
        new_row = b.read(slot="DY-A")
        assert new_row["revision"] == 2
        b.post("editor", path + "drafts", dict(edit_payload(new_row), patch={"action": "提供你的画图问题"}))
        carried = b.read(slot="DY-A")
        assert carried["adopted"] == ["title"]
        b.post("editor", path + "submissions", edit_payload(carried))
        reviewer = b.read("reviewer", "DY-A")
        signed = b.post(
            "reviewer",
            path + "reviews",
            dict(payload(reviewer), accepted=True, position="标题", reason="已核当前标题"),
        )
        run(b, fault, 3, 3)
        assert any(i["code"] == "evaluation" for i in b.read("reviewer", "DY-A")["assessment"]["issues"])
        b.post(
            "reviewer", path + "deliveries", dict(payload(reviewer), approval=signed["resource_id"]), code=409
        )
        b.post("editor", path + "drafts", dict(edit_payload(carried), patch={"action": "请说说你的画图问题"}))
        stale = b.read(slot="DY-A")
        b.post("editor", path + "submissions", edit_payload(stale), code=409)
        b.post(
            "editor",
            path + "drafts",
            dict(edit_payload(stale), patch={"title": "手工重写，先看短框能否完全重叠"}),
        )
        manual = b.read(slot="DY-A")
        assert not manual["adopted"] and manual["suggestions_paused"]
        b.post("editor", path + "submissions", edit_payload(manual))
        print("AC17", fault, "paused, repaired, both complete, 16 decisions, stale suggestions rejected")


def test_withdrawn(quality):
    desk, tokens, _ = quality
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        run(b)
        before = board(b)
        name = "H02"
        assert before["samples"][name]["category"] == "视频"
        change(b, "withdraw", before, case=name)
        past = board(b, number=1)
        assert name not in past["samples"]
        assert "10000, 12000" not in str(past)
        assert next(r for r in past["pair"]["items"] if r["name"] == "K03")["a"]["value"] == "E3 [2,3]"
        run(b, "standard", 1, 1)
        after = board(b)
        assert after["pair"]["status"] == "blocked" and len(after["pair"]["items"]) == 16
        blocked = next(t for t in after["pair"]["items"] if t["name"] == name)
        assert blocked["withdrawn"] and "a" not in blocked and "b" not in blocked
        change(b, "repair", after, 409)
        assert after["gate"]["paused"]


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
@pytest.mark.parametrize("channel", ["chrome", "msedge"])
def test_paired_ui(quality, channel):
    desk, tokens, _ = quality
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        release(b, "V-02")
        brief(b, "DY-A")
        draft(b, "DY-A")
        scenario(client, tokens, channel, "evaluation", ["maintainer", "director", "editor"])
        view = board(b)
        assert view["pair"]["reviewed"] == 16 and view["pair"]["verdict"] == "retain"
        assert all(r["opinion"]["elapsed"] is None for r in view["pair"]["items"])
        assert not view["gate"]["paused"] and view["gate"]["epoch"] == 3

@pytest.mark.parametrize("setup", ["batch"], indirect=True)
def test_tradeoff_cannot_override_a_single_retain(quality):
    desk, tokens, _ = quality
    with serve(desk=desk) as client:
        b = Browser(client, tokens)
        run(b)
        state = board(b, "director")
        example = state["tradeoff"]
        assert example["group"] == "EVAL-UX-01" and example["video"] == [20, 26]
        assert [sum(parts) for parts in zip(example["text"], example["video"], strict=True)] == [50, 44]
        cost = "独立算例总返工少六分钟，视频多六分钟，本轮没有真实人工计时"
        for row in state["pair"]["items"]:
            request = opinion(row["name"])
            if row["name"] == "H02":
                request.update(outcome="retain", stage="source", next="保留基线并复查音频缺口")
            change_result = change(b, "review", state, **request)
            state["pair"]["revision"] = change_result["revision"]
        change(b, "decision", state, 409, verdict="adopt", tradeoff=cost)
        change(b, "decision", state, verdict="retain", tradeoff=cost)
        pair = board(b, "director")["pair"]
        assert pair["verdict"] == "retain" and pair["reviewed"] == 16
        assert [r["name"] for r in pair["items"] if r["opinion"]["outcome"] == "retain"] == ["H02"]
