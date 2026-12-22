"""Transient local deployment only. No cloud, channel, model or billing provider."""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import sys
import time
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from sqlalchemy import URL, create_engine, event, text
from sqlalchemy.exc import SQLAlchemyError

from . import bundle, claims, desk

ROOT = Path(__file__).resolve().parents[2]
INBOX = Path("/run/rehearsal")
REVISION = "0012"
CHECKPOINT = 1


@dataclass(frozen=True)
class Activation:
    database: str
    release: str
    generation: str
    role: str
    descriptor: str

    def __post_init__(self):
        if not (re.fullmatch("lab858_[0-9a-f]{16}", self.database)
                and re.fullmatch("[0-9a-f]{64}", self.release)
                and re.fullmatch("[0-9a-f]{32}", self.generation)
                and self.role in {"api", "worker"}
                and re.fullmatch("[0-9a-f]{64}", self.descriptor)):
            raise ValueError("invalid release scope")


def accepts(run, row):
    return bool(row and row["db"] == run.database and row["release"] == run.release
                and row["role"] == "runtime_" + run.role and row["generation"] == run.generation
                and row["descriptor"] == run.descriptor and row["checkpoint"] == CHECKPOINT
                and row["extension"] == "1.0.0" and row["revision"] == REVISION
                and (row["phase"] == "active" or run.role == "api" and row["phase"] == "core"))


def application_engine(run, credential):
    url = URL.create("postgresql+psycopg", username="runtime_" + run.role, password=credential,
                     host="database", database=run.database, port=5432)
    engine = create_engine(url, connect_args={"connect_timeout": 3}, hide_parameters=True, pool_pre_ping=True,
                           pool_size=4, max_overflow=4, pool_timeout=3,
                           execution_options={"delivery_api": run.role == "api"})

    @event.listens_for(engine, "begin")
    def guard(conn):
        # The shared gate lock survives to COMMIT. Switching to maintenance waits for existing writers.
        conn.exec_driver_sql("SET LOCAL lock_timeout='2s'")
        conn.exec_driver_sql("SET LOCAL statement_timeout='4s'")
        row = conn.exec_driver_sql("""
            SELECT current_database() db, current_user AS role, g.*,
                (SELECT version_num FROM public.platform858_revision) revision,
                (SELECT extversion FROM pg_extension WHERE extname='vector'
                  AND extnamespace='public'::regnamespace) extension
            FROM rehearsal.locked_gate() g
            WHERE has_schema_privilege('runtime_api','p032_v1','USAGE')
              AND has_table_privilege('runtime_api','public.platform858_revision','SELECT')
              AND (SELECT count(*) = 116 AND bool_and(has_table_privilege('runtime_api',r.oid,'SELECT'))
                     FROM pg_class r WHERE r.relnamespace='p032_v1'::regnamespace AND r.relkind='r')
              AND (SELECT bool_and(has_table_privilege('runtime_api', 'p032_v1.' || item, 'INSERT'))
                     FROM unnest(ARRAY['audit_record','operation','evidence','service_result','desk_result',
                          'ledger_entry','paper_receipt','grade_sign','delivery']) AS required(item))
        """).mappings().one_or_none()
        if not accepts(run, row):
            raise SQLAlchemyError("inactive deployment")
        conn.info["delivery_phase"] = row["phase"]
        if run.role == "api":
            conn.exec_driver_sql("SELECT 1 FROM p032_v1.desk_document,p032_v1.desk_result,"
                                 "p032_v1.audit_record,p032_v1.ledger_entry,p032_v1.grade_sign LIMIT 0")
        elif not conn.exec_driver_sql("""
                SELECT has_table_privilege('p032_v1.attempt','INSERT')
                   AND has_column_privilege('p032_v1.attempt','can_write','UPDATE')
                   AND has_column_privilege('p032_v1.task','revision','UPDATE')
                   AND has_column_privilege('p032_v1.task','status','UPDATE')
            """).scalar_one():
            raise SQLAlchemyError("worker cannot complete")

    return engine


def work_once(engine):
    # Only the separately registered, side-effect-free verify_input jobs may run here.
    # The worker has no dispatch adapter. It cannot take over an unfinished provider call.
    with engine.begin() as conn:
        conn.execute(text("UPDATE rehearsal.pulse SET seen=clock_timestamp(), "
                          "ticks=ticks+1 WHERE singleton"))
        item = conn.execute(text("""
            SELECT p.acceptance,p.recovery_id,t.id,t.revision FROM rehearsal.probe p
              JOIN p032_v1.task t ON t.id=p.task_id
            WHERE t.status='queued' AND t.ready_at<=statement_timestamp()
            ORDER BY t.ready_at,t.id LIMIT 1
        """)).one_or_none()
        if not item:
            return False
        task = bundle.decode(bytes(item.acceptance), {})
        if not isinstance(task, claims.AcceptedTask) or task.task != item.id:
            raise ValueError("unsafe probe")
        attempt = uuid4()
        if not claims.claim(conn, task, item.recovery_id, attempt, item.revision):
            return False

    with engine.begin() as conn:
        # Complete under the same recovery generation, attempt and revision, with fresh grants.
        if not claims.finish(conn, task, item.recovery_id, attempt, item.revision + 1):
            raise ValueError("probe no longer permitted")
    return True


def work(engine):
    paused = None
    while True:
        try:
            advanced = work_once(engine)
            if advanced or paused is not False:
                print(json.dumps({"event": "probe_completed" if advanced else "worker_ready"}), flush=True)
            paused = False
        except (SQLAlchemyError, ValueError):
            if paused is not True:
                print('{"event":"worker_blocked"}', flush=True)
            paused = True
        time.sleep(0.75)


def check_release(root):
    raw = (root / "release.json").read_bytes()
    spec = json.loads(raw)
    if (spec["revision"], spec["checkpoint"]) != (REVISION, CHECKPOINT):
        raise ValueError("release format mismatch")
    for name, expected in spec["files"].items():
        file = (root / name).resolve(strict=True)
        if not file.is_relative_to(root) or sha256(file.read_bytes()).hexdigest() != expected:
            raise ValueError("release file mismatch")
    return sha256(raw).hexdigest()


def provision():
    # Only docker exec -i from the owning process, never an HTTP handler, argv or a host mount.
    data = sys.stdin.buffer.read(16 * 1024**2 + 1)
    if len(data) > 16 * 1024**2:
        raise ValueError("activation too large")
    with (INBOX / "partial").open("xb") as f:
        f.write(data)
    (INBOX / "partial").rename(INBOX / "ready")


def serve(engine, package):
    import uvicorn

    from .main import create_app

    raw = package["desk"].encode()
    if sha256(raw).hexdigest() != package["activation"]["descriptor"]:
        raise ValueError("invalid descriptor")
    blobs = {k: base64.b64decode(v, validate=True) for k, v in package["media"].items()}
    room = bundle.decode(raw, blobs, engine=engine, origin=package["origin"])
    if not isinstance(room, desk.Desk):
        raise ValueError("not a desk")
    app = create_app(desk=room)
    # Route templates and timings are recorded by the application. Never log raw requests or tracebacks.
    for name in ("uvicorn", "uvicorn.access", "uvicorn.error"):
        logging.getLogger(name).disabled = True
    cert, key = INBOX / "leaf.crt", INBOX / "leaf.key"
    with cert.open("xb") as f:
        f.write(package["cert"].encode("ascii"))
    with key.open("xb") as f:
        f.write(package["key"].encode("ascii"))
    config = uvicorn.Config(app, host="0.0.0.0", port=8443, ssl_certfile=str(cert), ssl_keyfile=str(key),
                            proxy_headers=False, server_header=False, log_config=None, access_log=False,
                            ws="none", timeout_graceful_shutdown=4)
    config.load()
    cert.unlink()
    key.unlink()
    uvicorn.Server(config).run()


def main(role):
    os.umask(0o077)
    if os.getenv("APP858_ENV") != "isolated" or os.getenv("DATABASE_URL") or os.getuid() == 0:
        raise RuntimeError("run in the isolated non-root container")
    if role == "provision":
        return provision()
    release = check_release(ROOT)
    path = INBOX / "ready"
    deadline = time.monotonic() + 90
    while not path.is_file():
        if time.monotonic() >= deadline:
            raise TimeoutError("activation missing")
        time.sleep(0.1)
    package = json.loads(path.read_bytes())
    path.unlink()
    run = Activation(**package["activation"])
    if role != run.role or release != run.release:
        raise ValueError("unexpected executable release")
    engine = application_engine(run, package.pop("credential"))
    try:
        if role == "api":
            serve(engine, package)
        else:
            work(engine)
    finally:
        engine.dispose()


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except Exception as exc:
        print(json.dumps({"event": "startup_failed", "class": type(exc).__name__}), file=sys.stderr)
        sys.exit(1)
