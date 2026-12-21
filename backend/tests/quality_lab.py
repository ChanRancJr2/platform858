"""Opt-in bounded local performance probes over the same disposable fixtures as the main suite."""

import re
from uuid import uuid4

import pytest
from sqlalchemy import text

from desk_lab import BASE, COOKIE
from postgres_lab import docker
from reception_lab import PAID, board, cash, freeze, item, link, publication, reason, reception, rows, url
from studio_lab import _next_progress, listing, production
from teaching_lab import (
    Browser, answer_body, ask, assessment_db, database, deployed, desk_db, engine, file, local,
    materials, migrated, reporting, room, sample, schedule, search, send, serve, setup, source_db,
    teaching, teaching_db, vectors, view,
)
from tests.quality_probe import Probe, record


def db_stats(desk):
    name = desk.engine.url.database
    assert re.fullmatch(r"lab858_[0-9a-f]{16}", name)
    cid = docker("ps", "--no-trunc", "--quiet", "--filter", "label=com.docker.compose.project=" + name)
    assert re.fullmatch("[a-f0-9]{64}", cid)
    record("container", memory=docker("stats", "--no-stream", "--format", "{{.MemUsage}}", cid),
           engine_bytes=int(docker("info", "--format", "{{.MemTotal}}")))


def expect(response, status=200):
    assert response.status_code == status and "no-store" in response.headers["cache-control"]
    return response


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
def test_operational_baseline(reception):
    desk, tokens, _ = reception
    db_stats(desk)
    with serve(desk=desk) as client, Probe(desk.engine) as meter:
        b = Browser(client, tokens)
        meter.measure("ten_workflows", 1, 1, lambda _: publication(b, desk))
        data = rows(b)
        first = data["M01"]
        item(b, "M01", "cashier")
        for row in data.values():
            for contact in row["contacts"]:
                meter.check()
                link(b, row, contact)
        subjects = [v for k,v in data.items() if k != "M06"]
        meter.measure("consult", 1, len(subjects),
                      lambda i: b.post("admissions", url(subjects[i], "consult"), reason()))
        for name, row in data.items():
            meter.check()
            b.post("admissions", url(row, "attribute"), reason())
            if name in PAID:
                b.post("admissions", url(row, "enroll"), reason())
            for receipt in row["receipts"]:
                if receipt["number"] != "P02":
                    cash(b, row, receipt["number"], receipt["cents"])

        payments = []
        for n in [8, 4, 1]:
            payments.extend(meter.measure("same_voucher", n, 24, lambda _: cash(b, first, "P02", 148000)))
        assert [r["state"] for r in payments].count("accept") == 1
        assert [r["state"] for r in payments].count("reuse") == 71
        assert len({r["resource_id"] for r in payments}) == 1
        assert item(b, "M01", "cashier")["net"] == 198000
        record("payments", accepted=1, reused=71, net_cents=198000)
        for n in [1, 4, 8]:
            meter.measure("admissions_read", n, 16, lambda _: expect(b.get("admissions", "reception")))
            meter.measure("works_read", n, 16, lambda _: expect(b.get("editor", "works")))
        meter.measure("snapshot", 1, 1, lambda _: freeze(b, 0))
        export = b.post("analyst", "results/exports",
                        {"expected_revision":1, "purpose":"reconcile", "scope":"channel_summary"})
        path = "results/exports/" + export["resource_id"]
        for n in [1, 4, 8]:
            output = meter.measure("export", n, 16, lambda _: expect(b.get("analyst", path)))
            assert all("total,4,930000,218000,712000" in r.text and "P02" not in r.text for r in output)
        assert board(b)["current"]
    db_stats(desk)


@pytest.mark.parametrize("setup", ["batch"], indirect=True)
def test_progress_baseline(production):
    desk, tokens, d = production
    with serve(desk=desk) as client, Probe(desk.engine) as meter:
        b = Browser(client, tokens)
        task = next(row for row in listing(b)["tracks"] if row["name"] == "V-02")
        path = "tasks/" + task["id"] + "/"
        headers = {"cookie":COOKIE+"="+tokens["editor"]}

        def open_stream(_):
            with client.stream("GET", BASE+path+"events", headers=headers) as stream:
                expect(stream)
                cursor = _next_progress(stream.iter_lines(), "task.ready")["cursor"]
                assert cursor == task["progress"]

        for n in [1, 4, 8]:
            meter.measure("status_get", n, 32, lambda _: expect(b.get("editor", path+"progress")))
            meter.measure("stream_ready", n, 16, open_stream)
        with desk.engine.begin() as c:
            grant = desk.studio.tracks["V-02"].job.task.grant
            c.execute(text("INSERT INTO p032_v1.grant_revocation VALUES(:grant,:proof,now())"),
                      {"grant": grant, "proof":d["permission"]})
        meter.measure("withdrawn_404", 8, 16, lambda _: expect(b.get("editor", path+"progress"),404))
        assert [row["name"] for row in listing(b)["tracks"]] == ["V-01"]
        record("withdrawn", rejected=16, unaffected=1)


def test_teaching_baseline(teaching):
    desk, tokens, _ = teaching
    db_stats(desk)
    with serve(desk=desk) as client, Probe(desk.engine) as meter:
        b = Browser(client, tokens)
        guard_state = view(b)

        def study(_):
            aid = ask(b, guard=guard_state)["resource_id"]
            send(b, aid)
            send(b, aid, cursor=1)

        meter.measure("question_two_segments", 1, 12, study)
        schedule(b)
        state = view(b)
        path = f"exam-attempts/{state['paper']['id']}/"
        body = answer_body(state, ("0","0","平顶"))
        key = str(uuid4())
        replies = meter.measure("same_submission_key", 8, 16,
            lambda _: b.post("alice", path+"submissions", body, key, 201))
        assert sum(not r["replayed"] for r in replies) == 1 and len({r["resource_id"] for r in replies}) == 1
        other = answer_body(state, ("1","0","平顶"))
        meter.measure("different_answer_409", 8, 16, lambda _: b.post("alice", path+"submissions", other, code=409))
        for n in [1, 4, 8]:
            got = meter.measure("receipt", n, 24, lambda _: expect(b.get("alice", path+"receipt")))
            assert all(r.json()["receipt"]["id"] == replies[0]["resource_id"] for r in got)
        with desk.engine.begin() as c:
            local(c)
            assert c.scalar(text("SELECT count(*) FROM paper_receipt WHERE exam_id=:id"), {"id":desk.academy.exam}) == 1
        record("exam", received=1, reused=15, changed_rejected=16)
    db_stats(desk)


def test_replay_after_leaving_while_answer_is_partial(teaching):
    from time import perf_counter_ns
    from teaching_lab import enroll, material_path, segments

    desk, tokens, _ = teaching
    with serve(desk=desk) as client, Probe(desk.engine) as meter:
        b = Browser(client, tokens)
        initial = view(b)
        aid = ask(b, guard=initial)["resource_id"]
        send(b, aid)
        partial = segments(b, aid).json()
        assert len(partial["parts"]) == 1
        links = [material_path(initial, "v32-126", mode) for mode in ("preview", "page", "attachment")]
        links.extend([f"classes/{initial['class_id']}/history?membership=1",
                      f"answers/{aid}/segments?membership=1&cursor=0"])
        assert all(expect(b.get("alice", uri)) for uri in links)
        completed = []

        def leave(_):
            enroll(b)
            completed.append(perf_counter_ns())

        meter.measure("leave_original_class", 1, 1, leave)
        start = completed[0]
        expect(b.get("alice", links[0]), 404)
        first_ms = round((perf_counter_ns() - start) / 1e6, 3)

        def reject(i):
            res = expect(b.get("alice", links[i % len(links)]), 404)
            assert all(s not in res.text for s in partial["parts"])

        for n in [1, 4, 8]:
            meter.measure("old_class_link_404", n, 20, reject)
        meter.measure("late_segment_409", 4, 8, lambda _: send(b, aid, 1, code=409))
        expect(b.get("bo", links[0]))
        assert view(b)["member"] is False
        with desk.engine.begin() as c:
            local(c)
            sent = c.scalar(text("""SELECT count(*) FROM answer_segment
                WHERE answer_id=:answer AND sent_ref IS NOT NULL"""), {"answer": aid})
            assert sent == 1
        record("class_withdrawn", first_denial_ms=first_ms, denied_links=61,
               retained_history_segments=sent, newly_released=0, rejected_writes=8)
