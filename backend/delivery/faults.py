"""Faults confined to the controller's own disposable synthetic installation."""

import json
import re
import time
from uuid import uuid4

from sqlalchemy import text

from . import build, docker, scenarios as flow, seed
from .stack import ensure, wait_for


def alerts(heartbeats, waited):
    ensure(waited >= 0, "negative waiting time")
    result = []
    if len(heartbeats) >= 3 and not any(heartbeats[-3:]):
        result.append("heartbeat")
    if waited >= 300:
        result.append("backlog")
    return result


def statement(stack, query, **params):
    with stack.engine.begin() as c:
        stack.verify_owner(c)
        row = c.execute(text(query), params)
        if row.returns_rows:
            return row.scalar()


def probe(stack, key):
    with stack.engine.begin() as c:
        stack.verify_owner(c)
        row = c.execute(text("""SELECT status,revision,count(a.id)
          FROM p032_v1.task t JOIN p032_v1.task_step s ON s.task_id=t.id
          LEFT JOIN p032_v1.attempt a ON a.step_id=s.id WHERE t.id=:id GROUP BY t.id"""), dict(id=key)).one()
        return tuple(row)


def ticks(stack):
    return statement(stack, "SELECT ticks FROM rehearsal.pulse")


def heartbeat(stack):
    initial = ticks(stack)
    wait_for(lambda: ticks(stack) > initial, timeout=16)


def reject(fn, error=ValueError):
    try:
        fn()
    except error:
        return
    raise ValueError("expected exercise rejection")


def unavailable(c):
    ensure(flow.alive(c) and c.get(flow.READY).status_code == 503, "failed to isolate unhealthy service")


def audit_status(stack, c, b):
    market = flow.market
    first = market.rows(b, "cashier")["M01"]
    key = str(uuid4())
    path = market.url(first, "post")
    body = {"number": "P02", "cents": 148000}
    b.post("cashier", path, body, key, 403, origin="https://127.0.0.1:1")
    count = "SELECT count(*) FROM p032_v1.ledger_entry"
    ensure(statement(stack, count) == 1, "expected one initial ledger entry")
    statement(stack, "REVOKE INSERT ON p032_v1.audit_record FROM runtime_api")
    unavailable(c)
    b.post("cashier", path, body, key, 503)
    ensure(statement(stack, count) == 1, "unaudited money movement")
    statement(stack, "GRANT INSERT ON p032_v1.audit_record TO runtime_api")
    flow.check_ready(c)
    ensure(b.get("cashier", "operations/current", key).status_code == 404, "phantom receipt")
    paid = b.post("cashier", path, body, key)
    check = b.get("cashier", "operations/current", key)
    ensure(check.status_code == 200 and check.json()["operation_id"] == paid["operation_id"]
           and statement(stack, count) == 2, "lost original receipt")
    return dict(rejected_origin=403, denied_audit=503, before_retry=404,
                original=check.status_code, entries=2)


def read_fault(stack, c):
    statement(stack, "REVOKE SELECT ON p032_v1.desk_document FROM runtime_api")
    unavailable(c)
    task = seed.enqueue(stack)
    time.sleep(2.0)
    ensure(probe(stack, task) == ("queued", 1, 0), "worker ignored invalid API role")
    statement(stack, "GRANT SELECT ON p032_v1.desk_document TO runtime_api")
    flow.check_ready(c)
    wait_for(lambda: probe(stack, task) == ("succeeded", 3, 1), timeout=20)
    return dict(live=200, ready=503, paused_attempts=0, recovered_attempts=1)


def worker_restart(stack, c, b):
    started = time.monotonic()
    stack.stop_process("worker", crash=True)
    task = seed.enqueue(stack)
    ensure(probe(stack, task) == ("queued", 1, 0), "unexpected claim during outage")
    ensure(flow.market.item(b, "M01")["net"] == 198000, "manual service unavailable")
    statement(stack, "UPDATE rehearsal.gate SET checkpoint=2")
    stack.boot("worker")
    unavailable(c)
    time.sleep(2.5)
    ensure(probe(stack, task) == ("queued", 1, 0), "incompatible worker claimed work")
    statement(stack, "UPDATE rehearsal.gate SET checkpoint=1")
    flow.check_ready(c)
    wait_for(lambda: probe(stack, task) == ("succeeded", 3, 1), timeout=20)
    elapsed = round(time.monotonic() - started, 3)
    ensure(elapsed <= 600, "worker outage exceeded target")
    for _ in range(2):
        stack.stop_process("worker")
        stack.boot("worker")
        heartbeat(stack)
        ensure(probe(stack, task) == ("succeeded", 3, 1), "duplicate after worker restart")
    return dict(seconds_to_finish=elapsed, restarts=2, attempts=1, checkpoint_refused=2)


def sse_reconnect(b):
    from desk_lab import BASE, COOKIE
    work = b.read()
    target = "tasks/" + work["work"] + "/"
    headers = {"cookie": COOKIE + "=" + b.tokens["editor"]}
    with b.client.stream("GET", BASE + target + "events", headers=headers) as r:
        ensure(r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream"), "SSE failed")
        lines = r.iter_lines()
        cursor, name, data = next(lines), next(lines), next(lines)
        ensure(name == "event: task.ready" and data.startswith("data: "), "initial SSE missing")
        row = json.loads(data[6:])
        ensure(cursor == "id: " + row["cursor"] and set(row) == {"cursor", "task_id", "revision"},
               "unexpected progress data")
    current = b.get("editor", target + "progress")
    ensure(current.status_code == 200 and current.json() == row and b.read()["progress"] == row["cursor"],
           "disconnected snapshot mismatch")
    return dict(ready=True, disconnected=True, refreshed=True)


def release_mismatch(stack, c):
    # This is the database's expected release, not the executable or any committed business data.
    wrong = "0" * 64
    statement(stack, "UPDATE rehearsal.gate SET release=:wrong", wrong=wrong)
    unavailable(c)
    task = seed.enqueue(stack)
    time.sleep(1.8)
    ensure(probe(stack, task) == ("queued", 1, 0), "wrong release claimed work")
    statement(stack, "UPDATE rehearsal.gate SET release=:release", release=stack.release)
    flow.check_ready(c)
    wait_for(lambda: probe(stack, task) == ("succeeded", 3, 1), timeout=20)
    return dict(rejected=503, restored=200, attempts=1)


def metadata_check(stack, scene, cert):
    stack.boot("worker")
    with flow.start(stack, scene, cert) as c:
        heartbeat(stack)
        b = flow.Browser(c, scene.tokens)
        row = flow.studio.listing(b)
        ensure(row["ready"] == ["V-01"] and row["extra"] == 0, "expected first independent source")
        reject(lambda: flow.prepare(b, space_limit={"E": 20.25}), RuntimeError)
        ensure(flow.studio.listing(b) == row, "capacity rejection changed original job")
        flow.prepare(b)
        flow.rights.send(b, "XHS-A")
        ensure(flow.rights.check(b, "XHS-A") == "confirmed", "missing article receipt")
        flow.first_enrollment(b)
        ensure(flow.market.item(b, "M01")["net"] == 50000, "missing first payment")
        yield "input", dict(synthetic_disk_rejected=True, sources=2, first_payment=50000)
        yield "disconnect", sse_reconnect(b)
        yield "usage", memory(stack)
        yield "desk", sample_reads(b)
        yield "citation", quality(stack, b)
        yield "read", read_fault(stack, c)
        yield "audit", audit_status(stack, c, b)
        yield "worker", worker_restart(stack, c, b)
        yield "version", release_mismatch(stack, c)
        yield "logging", logs(stack, scene, c)
        stack.phase("active", "locked")
        unavailable(c)


def logs(stack, scene, client):
    import subprocess
    canary = "synth-test-" + uuid4().hex
    # A random, non-secret marker would be visible if raw URLs/headers were logged.
    # The caller's API traffic was generated exclusively by this exercise.
    ensure(client.get(flow.LIVE + "?probe=" + canary, headers={"X-Example": canary}).status_code == 200,
           "missing diagnostic sample")
    result = {}
    for role in ("api", "worker", "database"):
        proc = subprocess.run(["docker", "logs", stack.ids[role]], capture_output=True, timeout=12)
        ensure(proc.returncode == 0, "diagnostic log unavailable")
        raw = (proc.stdout + proc.stderr).decode("utf8")
        ensure(all(item not in raw for item in [*scene.tokens.values(), *stack._passwords.values(),
               canary, "PRIVATE KEY", "X-CSRF-Token", "Idempotency-Key", "__Host-platform858", "Traceback",
               "私信发送你画的卷积图"]), "diagnostic exposure")
        if role in {"api", "worker"}:
            entries = [json.loads(line) for line in raw.splitlines() if line]
            ensure(entries, "no service logs")
            for evt in entries:
                if role == "api":
                    ensure(set(evt) == {"event", "request_id", "route", "status", "elapsed_ms"}
                           and evt["event"] == "http_request" and re.fullmatch("[0-9a-f]{32}", evt["request_id"])
                           and not re.search(r"[a-f0-9]{8}-[a-f0-9]{4}-|[?=]", evt["route"]), "unsafe request log")
                else:
                    ensure(set(evt) == {"event"} and evt["event"] in {
                        "worker_ready", "worker_blocked", "probe_completed"}, "unexpected worker log")
        result[role] = len(raw.splitlines())
    return result


def quality(stack, b):
    """Exercise the fixed synthetic set and the old paired index, never a provider."""
    from app import gateway, materials
    from app.retrieval import Insufficient

    suite = seed.evaluation_lab
    request, indexed = seed.prepare_call(stack)
    job, docs, d, _ = indexed
    src = job.brief.sources[0]
    ensure(request.draft.basis and job.brief.index, "missing originally authorized retrieval")
    feature_count = statement(stack, "SELECT count(*) FROM p032_v1.member_feature")
    ensure(feature_count > 0, "missing paired index")
    with stack.engine.begin() as c:
        stack.verify_owner(c)
        seed.material_lab.change(c, src.scope, d, 1, False)
    reject(lambda: gateway.prepare(stack.engine, job, docs.__getitem__), Insufficient)
    reject(lambda: gateway.reserve(stack.engine, request, uuid4()), Insufficient)
    with stack.engine.begin() as c:
        stack.verify_owner(c)
        new = seed.material_lab.change(c, src.scope, d, 2)
        ensure(materials.current(c, src.scope) == new and new != src.permit, "old grant reinstated")
    reject(lambda: gateway.prepare(stack.engine, job, docs.__getitem__), Insufficient)
    ensure(statement(stack, "SELECT count(*) FROM p032_v1.member_feature") == feature_count
           and statement(stack, "SELECT count(*) FROM p032_v1.model_call") == 0, "old index dispatched")
    flow.brief(b, "DY-A")
    path, w = flow.draft(b, "DY-A")
    edit = flow.edit_payload(w)
    saved = b.post("editor", path + "suggestions", edit)["resource_id"]
    ensure(b.get("editor", path + "suggestions/" + saved).status_code == 200, "missing synthetic suggestion")
    suite.run(b, "citation")
    violation = suite.board(b)
    failed = [t["name"] for t in violation["pair"]["items"] if t["status"] == "violation"]
    ensure(violation["gate"]["paused"] and failed == ["K03"], "wrong citation went undetected")
    ensure(b.get("editor", path + "suggestions/" + saved).status_code == 404, "stale suggestion visible")
    b.post("editor", path + "adoptions", dict(edit, suggestion=saved, fields=["title"]), code=409)
    suite.change(b, "resume", violation, 409)
    suite.change(b, "repair", violation)
    suite.run(b, "standard", 1, 2)
    full = suite.board(b)
    ensure(len(full["pair"]["items"]) == 16 and full["pair"]["status"] == "same"
           and full["gate"]["paused"], "no full post-repair comparison")
    approved = suite.authorize(b, full)
    suite.change(b, "resume", approved)
    ensure(not suite.board(b)["gate"]["paused"]
           and b.get("editor", path + "suggestions/" + saved).status_code == 404, "stale release resumed")
    return dict(index_rows=feature_count, regrant_revision=new.rev, stopped=failed,
                review=approved["pair"]["reviewed"], result=full["pair"]["status"], provider_requests=0)


def sample_reads(b, count=24):
    from math import ceil
    samples = []
    for _ in range(count):
        started = time.perf_counter()
        ensure(b.read()["state"] == "confirmed", "unexpected desk during measurement")
        samples.append(round(1000 * (time.perf_counter()-started), 3))
    ranked = sorted(samples)
    return dict(samples_ms=samples, n=count, workers=1, errors=0, retries=0, p50=ranked[ceil(.5*count)-1],
                p95=ranked[ceil(.95*count)-1], maximum=ranked[-1])


def memory(stack):
    names = sorted(stack.ids)
    rows = docker.call("stats", "--no-stream", "--format", "{{.ID}}|{{.MemUsage}}|{{.PIDs}}",
                       *(stack.ids[k] for k in names))
    data = {}
    for line in rows.splitlines():
        prefix, mem, pid = line.split("|")
        name, = [k for k in names if stack.ids[k].startswith(prefix)]
        data[name] = {"memory": mem, "pids": int(pid)}
    ensure(set(data) == set(names), "partial resource sample")
    return dict(containers=data, host=build.resources(160))
