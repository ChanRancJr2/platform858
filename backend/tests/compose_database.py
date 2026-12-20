"""One private Compose project per smoke test, using only the local PostgreSQL image."""
import json
import os
import re
import secrets

import pytest
from sqlalchemy import URL, create_engine, text

from postgres_lab import ROOT, check_local_docker, docker


@pytest.fixture(scope="module")
def database():
    yield from disposable_database()


VECTOR_IMAGE = "pgvector/pgvector@sha256:0a878d7e36210c23fc5a08d526a399a0c27726ac33e739e3dbfc78f5dea106ba"


def disposable_database(*, vector=False):
    check_local_docker()
    name = "lab858_" + secrets.token_hex(8)
    password = secrets.token_urlsafe(32)
    env = {k: v for k, v in os.environ.items() if not k.startswith("COMPOSE_")}
    env.update(LAB_NAME=name, POSTGRES_PASSWORD=password, COMPOSE_DISABLE_ENV_FILE="1")

    files = ["-f", str(ROOT.parent / "deploy/compose.verify.yaml")]
    if vector:
        files.extend(["-f", str(ROOT.parent / "deploy/compose.vector.yaml")])
        assert docker("image", "inspect", VECTOR_IMAGE, "--format", "{{.Os}}/{{.Architecture}}") == "linux/amd64"

    def compose(*args):
        return docker("compose", "-p", name, *files, *args, env=env)

    assert not compose("ps", "-aq")
    try:
        compose("up", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "28")
        cid = compose("ps", "-q", "database")
        assert re.fullmatch("[a-f0-9]{64}", cid)
        if vector:
            assert docker("inspect", "--format", "{{.Image}}", cid) == docker(
                "image", "inspect", VECTOR_IMAGE, "--format", "{{.Id}}")
        mounts = json.loads(docker("inspect", "--format", "{{json .Mounts}}", cid))
        assert all(m["Type"] == "tmpfs" for m in mounts)
        if vector:
            ram = json.loads(docker("inspect", "--format", "{{json .HostConfig.Tmpfs}}", cid))
            assert "/var/lib/postgresql/data" in ram
        address = docker("port", cid, "5432/tcp")
        assert re.fullmatch(r"127\.0\.0\.1:\d+", address)
        url = URL.create("postgresql+psycopg", username="postgres", password=password,
                         host="127.0.0.1", port=int(address.split(":")[1]), database=name)
        engine = create_engine(url, connect_args={"connect_timeout": 3}, hide_parameters=True)
        try:
            with engine.connect() as conn:
                assert conn.scalar(text("SELECT current_database()")) == name
                assert conn.get_isolation_level() == "READ COMMITTED"
            yield engine
        finally:
            engine.dispose()
    finally:
        compose("down", "--volumes", "--timeout", "3")
        assert not docker("ps", "-aq", "--filter", "label=com.docker.compose.project=" + name)
        print("Compose project removed", name)
