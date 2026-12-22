"""One uniquely named, short-lived Compose project per installation. Never attach to an existing DB."""

from __future__ import annotations

import base64
import json
import os
import re
import secrets
import time
from contextlib import contextmanager
from dataclasses import asdict
from hashlib import sha256
from uuid import uuid4

import psycopg
from psycopg import sql
from sqlalchemy import URL, create_engine, text

from app.local_runtime import Activation, CHECKPOINT, REVISION

from . import build, docker, image
from .loopback import Loopback

DEPLOY = build.ROOT / "deploy"
COMPOSE = DEPLOY / "compose.local.yaml"
LAB = "lab858_"


def ensure(ok, reason):
    if not ok:
        raise ValueError(reason)


def wait_for(probe, timeout=35):
    end = time.monotonic() + timeout
    while True:
        if (value := probe()):
            return value
        if time.monotonic() > end:
            raise TimeoutError("probe deadline reached")
        time.sleep(0.25)


class Stack:
    def __init__(self, release, purpose):
        if purpose not in {"demo", "test", "restore"}:
            raise ValueError("unsupported environment")
        self.name = LAB + secrets.token_hex(8)
        self.project = "p858" + purpose + self.name[7:]
        self.purpose = purpose
        self.release, self.tag = release, image.reference(release)
        self.generation = uuid4().hex
        self._passwords = {k: secrets.token_urlsafe(32) for k in ("postgres", "api", "worker")}
        self.engine = None
        self.ids = {}
        self.links = {}
        self.origin = None
        self._live = False
        self.clearance = None

    def compose(self, *args, timeout=60):
        env = {k: v for k, v in os.environ.items() if not k.startswith("COMPOSE_")}
        env.update(REHEARSAL_DB=self.name, REHEARSAL_IMAGE=self.tag,
                   POSTGRES_PASSWORD=self._passwords["postgres"], COMPOSE_DISABLE_ENV_FILE="1")
        return docker.call("compose", "-p", self.project, "-f", str(COMPOSE), *args, env=env, timeout=timeout)

    def container(self, name):
        identity = self.compose("ps", "-aq", name)
        ensure(re.fullmatch(r"[a-f0-9]{64}", identity), "expected one disposable instance")
        info = json.loads(docker.call("inspect", identity))[0]
        labels = info["Config"]["Labels"]
        ensure(labels["com.docker.compose.project"] == self.project
               and labels["com.docker.compose.service"] == name, "wrong service")
        ensure(all(m["Type"] == "tmpfs" for m in info["Mounts"]), "unapproved mount")
        host = info["HostConfig"]
        network, = info["NetworkSettings"]["Networks"]
        ensure(network == self.project + "_default" and not host["Binds"] and not host["Privileged"],
               "unexpected service network or privileges")
        if name == "database":
            ensure(info["Image"] == build.PG_IMAGE.split("@")[1]
                   and "/var/lib/postgresql/data" in host["Tmpfs"], "unexpected database image or storage")
        else:
            ensure(info["Image"] == self.image_id and host["ReadonlyRootfs"]
                   and info["Config"]["User"] == "10001:10001" and "/run/rehearsal" in host["Tmpfs"],
                   "incorrect service version or storage")
        ensure(not host["PortBindings"], "container ports must not be published")
        self.ids[name] = identity
        return identity

    def port(self, name):
        if name not in self.links:
            self.links[name] = Loopback(self.ids["link"], name)
        return self.links[name].server_address[1]

    def start(self):
        docker.local_only()
        build.resources(512)
        self.image_id = image.verify(self.tag, self.release, image.inspect_base())
        ensure(not self.compose("ps", "-aq") and not docker.call(
            "network", "ls", "-q", "--filter", "label=com.docker.compose.project=" + self.project),
            "refusing existing installation")
        self._live = True
        self.compose("up", "--pull", "never", "--no-build", "--wait", "--wait-timeout", "35", "database", "link")
        self.container("database")
        ensure(docker.call("network", "inspect", self.project + "_default",
                           "--format", "{{.Internal}}") == "true", "network is not internal")
        self.container("link")
        self.pgport = self.port("database")
        url = URL.create("postgresql+psycopg", username="postgres", password=self._passwords["postgres"],
                         host="127.0.0.1", port=self.pgport, database=self.name)
        self.engine = create_engine(url, hide_parameters=True, connect_args={"connect_timeout": 3},
                                    pool_size=3, max_overflow=2, pool_pre_ping=True)
        with self.engine.begin() as c:
            self.verify_owner(c)
            ensure(not c.scalar(text("SELECT to_regclass('public.platform858_revision')")),
                   "installation is not empty")
            server = c.scalar(text("SHOW server_version"))
            ensure(server.startswith("17."), "unexpected server version")
            self.server = server.split(" ")[0]
        return self

    def verify_owner(self, conn):
        ensure(self._live and conn.scalar(text("SELECT current_database()")) == self.name
               and conn.scalar(text("SELECT current_user")) == "postgres"
               and conn.engine is self.engine and conn.engine.url.port == self.pgport
               and conn.engine.url.host == "127.0.0.1", "installation mismatch")

    def exec_db(self, *args, data=None):
        ensure(self._live and self.ids.get("database"), "database missing")
        return docker.call("exec", "-i", self.ids["database"], *args, binary=True, data=data, timeout=90)

    def sql(self, file):
        raw = (DEPLOY / file).read_bytes()
        self.exec_db("psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "-1", "-U", "postgres",
                     "-d", self.name, data=raw)

    def migrate(self, *, inject=False):
        from alembic import command
        from alembic.config import Config
        from argparse import Namespace
        from io import StringIO

        out = StringIO()
        config = Config(build.ROOT / "backend/alembic.ini", output_buffer=out, cmd_opts=Namespace(x=[]))
        command.upgrade(config, REVISION, sql=True)
        plan = out.getvalue()
        ensure(plan.count("COMMIT;") == 1, "migration must be atomic")
        with self.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            self.verify_owner(c)
            db = c.connection.driver_connection
            if inject:
                try:
                    db.execute(plan.replace("COMMIT;", "SELECT 1/0; COMMIT;"))
                except psycopg.errors.DivisionByZero:
                    db.execute("ROLLBACK")
                else:
                    raise ValueError("expected migration failure")
                ensure(not db.execute("SELECT to_regclass('public.platform858_revision')").fetchone()[0]
                       and not db.execute("SELECT to_regnamespace('p032_v1')").fetchone()[0],
                       "interrupted migration left tables")
            db.execute(plan)
        self.revision()
        self.sql("runtime.sql")
        self.roles()

    def revision(self):
        with self.engine.begin() as c:
            self.verify_owner(c)
            ensure(c.scalar(text("SELECT version_num FROM public.platform858_revision")) == REVISION
                   and c.scalar(text("SELECT extversion FROM pg_extension WHERE extname='vector'")) == "1.0.0",
                   "schema or extension mismatch")
            fk = c.execute(text("""SELECT count(*),bool_and(convalidated) FROM pg_constraint
                            WHERE connamespace='p032_v1'::regnamespace AND contype='f'""")).one()
            ensure(tuple(fk) == (314, True), "unvalidated foreign keys")

    def roles(self):
        with self.engine.begin() as c:
            self.verify_owner(c)
            db = c.connection.driver_connection
            for role in ("api", "worker"):
                db.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
                                   "NOINHERIT CONNECTION LIMIT 10 PASSWORD {}").format(
                    sql.Identifier("runtime_" + role), sql.Literal(self._passwords[role])))
        self.sql("runtime-grants.sql")

    def bind(self, descriptor, *, restored=False):
        self.descriptor = sha256(descriptor).hexdigest()
        with self.engine.begin() as c:
            self.verify_owner(c)
            args = dict(release=self.release, generation=self.generation,
                        descriptor=self.descriptor, checkpoint=CHECKPOINT)
            if restored:
                result = c.execute(text("""UPDATE rehearsal.gate SET generation=:generation
                    WHERE phase='locked' AND release=:release AND descriptor=:descriptor
                    AND generation<>:generation AND checkpoint=:checkpoint"""), args)
                c.execute(text("UPDATE rehearsal.pulse SET seen=NULL,ticks=0"))
            else:
                result = c.execute(text("""INSERT INTO rehearsal.gate VALUES
                    (true,:release,:generation,:descriptor,:checkpoint,'locked')"""), args)
            ensure(result.rowcount == 1, "cannot bind release")

    def phase(self, old, new):
        ensure(new in {"locked", "core", "active"}, "bad state")
        if self.purpose == "restore" and new != "locked":
            ensure(self.clearance and (old, new) in {("locked", "core"), ("core", "active")},
                   "recovery evidence or order missing")
        with self.engine.begin() as c:
            self.verify_owner(c)
            c.execute(text("SET LOCAL lock_timeout='8s'"))
            if self.purpose == "restore" and new != "locked":
                row = c.execute(text("""SELECT gap_digest, core_checked FROM rehearsal.clearance
                    WHERE generation=:generation AND descriptor=:descriptor FOR UPDATE"""),
                    dict(generation=self.generation, descriptor=self.descriptor)).one_or_none()
                ensure(row and row.gap_digest == self.clearance and (new == "core" or row.core_checked),
                       "incomplete recovery clearance")
            result = c.execute(text("""UPDATE rehearsal.gate SET phase=:new
                WHERE phase=:old AND generation=:generation AND release=:release AND descriptor=:descriptor
                AND checkpoint=:checkpoint"""), dict(new=new, old=old, generation=self.generation,
                release=self.release, descriptor=self.descriptor, checkpoint=CHECKPOINT))
            ensure(result.rowcount == 1, "phase conflict")

    def boot(self, role, *, certificate=None, raw=None, blobs=None):
        run = Activation(self.name, self.release, self.generation, role, self.descriptor)
        self.compose("up", "--pull", "never", "--no-build", "--no-deps", "-d", "--force-recreate", role)
        cid = self.container(role)
        package = dict(activation=asdict(run), credential=self._passwords[role])
        if role == "api":
            self.origin = "https://127.0.0.1:" + str(self.port("api"))
            cert, key, _ = certificate
            ensure(sha256(raw).hexdigest() == self.descriptor, "descriptor mismatch")
            package.update(origin=self.origin, desk=raw.decode("utf8"),
                           cert=cert.read_text("ascii"), key=key.read_text("ascii"),
                           media={k: base64.b64encode(v).decode() for k, v in blobs.items()})
        docker.call("exec", "-i", cid, "python", "-m", "app.local_runtime", "provision",
                    data=json.dumps(package, separators=(",", ":")).encode())

    def stop_process(self, role, *, crash=False):
        ensure(role in {"api", "worker"} and role in self.ids, "unknown process")
        docker.call("kill" if crash else "stop", self.ids[role])

    def close(self):
        if self.engine is not None:
            self.engine.dispose()
        for link in self.links.values():
            link.close()
        if self._live:
            self.compose("down", "--volumes", "--timeout", "5")
            for resource in ("container", "network", "volume"):
                options = ["-a"] if resource == "container" else []
                ensure(not docker.call(resource, "ls", *options, "-q", "--filter",
                                       "label=com.docker.compose.project=" + self.project),
                       "disposable resource remains")
            self._live = False


@contextmanager
def installation(release, purpose):
    stack = Stack(release, purpose)
    try:
        yield stack.start()
    finally:
        stack.close()
