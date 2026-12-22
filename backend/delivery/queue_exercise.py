"""D85 local fault comparison. One temporary gateway, no live installation and no persistent worker."""

from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
from time import monotonic, sleep
from uuid import uuid4
from zipfile import ZipFile

from psycopg import sql
from sqlalchemy import create_engine, text

from app import academy, gateway, materials
from app.campaign import Operator
from app.retrieval import Insufficient

from . import broker, build, docker, faults, image, receiver, seed
from .stack import ensure, installation, wait_for

BASE = "/run/rehearsal"
MODULE = Path(__file__).parent
DEPS = BASE + "/lib"
BOOT = """
from io import BytesIO
import sys,zipfile
with zipfile.ZipFile(BytesIO(sys.stdin.buffer.read(14*1024**2))) as z:
    z.extractall('/run/rehearsal')
"""


def provision(stack):
    locked, size = broker.wheels()
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        for entry in locked:
            raw = build.checked_bytes((broker.CACHE / entry.filename).read_bytes(), entry.size, entry.digest)
            archive.writestr(entry.filename, raw)
        archive.writestr("packages.txt", "".join(w.requirement + "\n" for w in locked))
        for name in ("receiver.py", "queue_process.py"):
            archive.writestr(name, (MODULE / name).read_bytes())
    cid = stack.ids["link"]
    docker.call("exec", "-i", cid, "python", "-IS", "-c", BOOT, data=buffer.getvalue())
    docker.call("exec", "-e", "TMPDIR=" + BASE, cid, "python", "-m", "pip", "--isolated",
                "--disable-pip-version-check", "install", "--target", DEPS, "--no-index", "--no-compile",
                "--no-deps", "--no-cache-dir", "--find-links", BASE, "--only-binary=:all:",
                "--require-hashes", "-r", BASE + "/packages.txt")
    docker.call("exec", "-e", "PYTHONPATH=" + DEPS, cid, "python", "-m", "pip", "check")
    return dict(wheels=len(locked), expanded=size, wheel_bytes=sum(w.size for w in locked))


@contextmanager
def temporary_redis(stack, secret):
    ensure(broker.REDIS in docker.image(broker.REDIS)["RepoDigests"], "unapproved Redis build")
    network = stack.project + "_default"
    name = stack.project + "-queue"
    cid = docker.call("create", "--pull=never", "--name", name, "--network", network, "--network-alias", "queue",
                      "--user", "redis:redis", "--cap-drop", "ALL", "--read-only", "--security-opt",
                      "no-new-privileges", "--tmpfs", "/data:rw,size=32m", "--memory", "96m", "--cpus", "1",
                      "--pids-limit", "48", "--env", "LAB_SECRET", broker.REDIS, "sh", "-ec",
                      """printf 'requirepass %s\\nsave ""\\nappendonly no\\n' "$LAB_SECRET" | redis-server -""",
                      env={**os.environ, "LAB_SECRET": secret})
    ensure(re.fullmatch("[a-f0-9]{64}", cid), "no Redis container")
    try:
        info = json.loads(docker.call("inspect", cid))[0]
        ensure(info["Image"] == broker.REDIS.split("@")[1] and not info["HostConfig"]["PortBindings"]
               and not info["HostConfig"]["Binds"] and info["HostConfig"]["NetworkMode"] == network
               and all(m["Type"] == "tmpfs" for m in info["Mounts"]), "unsafe broker instance")
        start_broker(cid)
        yield cid
    finally:
        ensure(docker.call("rm", "-f", "-v", cid) == cid, "temporary broker removal failed")
        ensure(not docker.call("ps", "-aq", "--filter", "id=" + cid), "broker still present")


def start_broker(cid):
    docker.call("start", cid)

    def ping():
        try:
            return docker.call("exec", cid, "sh", "-ec",
                               'REDISCLI_AUTH="$LAB_SECRET" redis-cli ping') == "PONG"
        except docker.EngineError:
            return False
    wait_for(ping, timeout=12)


def transport(stack, config, command, duty=None, expected=0):
    message = dict(command=command, database=stack.name, duty=str(duty), expected=expected,
                   broker=config["broker"])
    if command in ("interrupted", "drain"):
        message["consumer"] = config["consumer"]
    p = subprocess.run(["docker", "exec", "-i", "-e", "PYTHONPATH=" + DEPS + ":/srv/backend",
                        stack.ids["link"], "python", "-u", BASE + "/queue_process.py"],
                       input=json.dumps(message).encode(), capture_output=True, timeout=45)
    if command == "interrupted" and p.returncode == 42:
        return "interrupted-before-ack"
    if p.returncode:
        if p.stdout.startswith(b'{"failure":'):
            diagnostic = json.loads(p.stdout)
            print(diagnostic["failure"], diagnostic["source"], flush=True)
        raise RuntimeError("isolated consumer failed")
    return json.loads(p.stdout)


def setup(stack, password):
    with stack.engine.begin() as c:
        stack.verify_owner(c)
        c.connection.driver_connection.execute(sql.SQL(
            "CREATE ROLE runtime_consumer LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
            "NOINHERIT CONNECTION LIMIT 3 PASSWORD {}").format(sql.Literal(password)))
    stack.sql("queue-lab.sql")


def cache(c, scope_id, rev, target, digest):
    c.execute(text("INSERT INTO transport_lab.lookup_cache VALUES (:scope,:rev,:target,:digest)"),
              dict(scope=scope_id, rev=rev, target=target, digest=digest))


def group(stack):
    request, indexed = seed.prepare_call(stack)
    job, docs, d, _ = indexed
    source, = job.brief.sources
    ensure(source.permit.rev == 1 and request.draft.basis and job.brief.index, "missing retrieval")
    with stack.engine.begin() as c:
        stack.verify_owner(c)
        cache(c, source.permit.scope, 1, d["parser"], request.fingerprint)
    return request, d, source


def withdraw(stack, case, route, *, fail=False):
    request, d, source = case
    actor = Operator(d["org"], d["person"], "manager", frozenset([source.permit.scope]), d["env"], "03")
    with stack.engine.begin() as c:
        stack.verify_owner(c)
        c.execute(text("SET LOCAL search_path=p032_v1,pg_catalog,pg_temp"))
        refused = seed.material_lab.change(c, source.scope, d, 1, False)
        duty = academy.assignment(c, None, actor, "03", "04", receiver.KIND,
                                  source.permit.scope, d["parser"], seq=refused.rev)
        c.execute(text("INSERT INTO transport_lab.outbox(duty_id,path) VALUES(:id,:path)"),
                  dict(id=duty, path=route))
        if fail:
            raise InterruptedError("interrupted before commit")
    faults.reject(lambda: gateway.reserve(stack.engine, request, uuid4()), Insufficient)
    return duty


def granted(stack, case):
    _, _, source = case
    with stack.engine.begin() as c:
        stack.verify_owner(c)
        return materials.current(c, source.scope)


def regrant(stack, case):
    _, d, source = case
    with stack.engine.begin() as c:
        stack.verify_owner(c)
        new = seed.material_lab.change(c, source.scope, d, 2)
        cache(c, source.permit.scope, new.rev, d["parser"], sha256(b"independent-new-approval").hexdigest())
        ensure(new.rev == 3, "missing new grant")


def pending(stack, key):
    return faults.statement(stack, """SELECT count(*) FROM transport_lab.outbox o
        LEFT JOIN p032_v1.duty_receipt r USING(duty_id) WHERE duty_id=:key AND r.duty_id IS NULL""", key=key)


def result(stack, case, key):
    with stack.engine.begin() as c:
        stack.verify_owner(c)
        row = c.execute(text("""SELECT count(*),sum(effect),count(*) FILTER(WHERE redelivered)
                          FROM transport_lab.consumptions WHERE duty_id=:key"""), dict(key=key)).one()
        kept = c.scalars(text("SELECT revision FROM transport_lab.lookup_cache WHERE scope_id=:scope"),
                         dict(scope=case[2].permit.scope)).all()
        receipts = c.scalar(text("SELECT count(*) FROM p032_v1.duty_receipt WHERE duty_id=:key"), dict(key=key))
        registered = c.scalar(text("SELECT recorded_sends FROM transport_lab.outbox WHERE duty_id=:key"),
                              dict(key=key))
    ensure(kept == [3] and receipts == 1 and row[1] == 1 and not pending(stack, key), "bad cleanup")
    return dict(consumed=row[0], effects=int(row[1]), redelivered=row[2], receipts=receipts,
                registered=registered, retained_revision=3)

def compare(stack, config, cid):
    first, other = group(stack), group(stack)
    local = create_engine(stack.engine.url.set(username="runtime_consumer", password=config["consumer"]),
                          hide_parameters=True, connect_args={"connect_timeout": 3})
    try:
        faults.reject(lambda: withdraw(stack, first, "database", fail=True), InterruptedError)
        ensure(granted(stack, first) == first[2].permit and not faults.statement(
            stack, "SELECT count(*) FROM transport_lab.outbox"), "rollback left a pending delivery")
        t = monotonic()
        direct = withdraw(stack, first, "database")
        ensure(granted(stack, first) is None and granted(stack, other) == other[2].permit, "late withdrawal")
        faults.reject(lambda: receiver.process(local, stack.name, str(direct), route="broker"))
        regrant(stack, first)
        for _ in range(4):
            receiver.process(local, stack.name, str(direct), route="database")
        control = result(stack, first, direct)
        control["seconds"] = round(monotonic()-t, 3)
        ensure(control["consumed"] == 4, "incorrect local count")
        print("local", control, flush=True)
    finally:
        local.dispose()
    ensure(transport(stack, config, "count") == [0, 0, 0], "busy broker")
    docker.call("stop", "-t", "4", cid)
    ensure(docker.call("inspect", "--format", "{{.State.Running}}", cid) == "false", "broker still running")
    start = monotonic()
    key = withdraw(stack, other, "broker")
    ensure(granted(stack, other) is None and granted(stack, first).rev == 3, "broker blocked withdrawal")
    stopped_ms = round((monotonic() - start)*1000, 3)
    ensure(transport(stack, config, "send", key) == "offline", "message accepted without broker")
    ensure(pending(stack, key) == 1, "missing backlog")
    print("withdrawal while down", stopped_ms, "ms, pending 1", flush=True)
    start_broker(cid)
    # Simulate loss after the broker accepted, before the producer could record the send.
    ensure(transport(stack, config, "send", key) == "published", "publish failed")
    ensure(transport(stack, config, "count") == [1, 0, 0] and pending(stack, key) == 1,
           "submission confused with receipt")
    ensure(faults.statement(stack, "SELECT recorded_sends FROM transport_lab.outbox WHERE duty_id=:key",
                            key=key) == 0, "unexpected sender confirmation")
    regrant(stack, other)
    for _ in range(3):
        ensure(transport(stack, config, "send", key) == "published", "repeat failed")
        faults.statement(stack, "UPDATE transport_lab.outbox SET recorded_sends=recorded_sends+1 "
                         "WHERE duty_id=:key", key=key)
    ensure(transport(stack, config, "count") == [4, 0, 0], "test deliveries missing")
    print("original plus three copies", flush=True)
    ensure(transport(stack, config, "interrupted", key, 1) == "interrupted-before-ack", "missing process loss")
    unacked = transport(stack, config, "count")
    ensure(unacked == [3, 1, 1] and pending(stack, key) == 0, "broker ack and business receipt not separated")
    print("after commit before ack", unacked, flush=True)
    sleep(3.2)  # the isolated transport's visibility timeout is three seconds
    observed = transport(stack, config, "drain", key, 4)
    ensure(len(observed) == 4 and not any(effect for effect, _ in observed)
           and sum(replay for _, replay in observed) == 1, "incorrect post-crash redelivery")
    ensure(transport(stack, config, "count") == [0, 0, 0], "outstanding messages")
    replay = result(stack, other, key)
    ensure(replay["consumed"] == 5 and replay["registered"] == 3 and replay["redelivered"] == 1,
           "wrong number of consumptions")
    ensure(not faults.statement(stack, "SELECT count(*) FROM p032_v1.model_call")
           and faults.statement(stack, "SELECT count(*) FROM p032_v1.member_feature") == 204,
           "unexpected inference or removal of historical features")
    return dict(database=control, broker=replay, failed_send=1, published=4, pending_while_down=1,
                committed_before_ack=unacked, broker_end=[0, 0, 0], withdrawal_ms=stopped_ms,
                broker_seconds=round(monotonic()-start, 3), model_calls=0, rollback=True, features=204)


def run():
    ensure(__debug__, "run without optimization")
    os.environ["APP858_ENV"] = "test"
    broker.require_local()
    config = {key: secrets.token_urlsafe(32) for key in ("consumer", "broker")}
    release = image.release_id()
    start = monotonic()
    record = dict(release=release, lock=broker.FROZEN, redis=broker.REDIS, before=build.resources(512))
    with installation(release, "test") as stack:
        stack.migrate()
        setup(stack, config["consumer"])
        record.update(provision(stack))
        print("provisioned", record["wheels"], flush=True)
        with temporary_redis(stack, config["broker"]) as cid:
            record.update(compare(stack, config, cid))
    record.update(elapsed=round(monotonic()-start, 3), after=build.resources(1))
    print(json.dumps(record, sort_keys=True), flush=True)


if __name__ == "__main__":
    try:
        run()
    except Exception as exc:
        import traceback
        print("stopped", type(exc).__name__, getattr(getattr(exc, "orig", exc), "sqlstate", None))
        for f in traceback.extract_tb(exc.__traceback__):
            if Path(f.filename).parent == MODULE:
                print(Path(f.filename).name, f.lineno, f.name)
        if type(exc) is ValueError and re.fullmatch("[a-zA-Z -]{3,80}", str(exc)):
            print(str(exc))
        sys.exit(1)
