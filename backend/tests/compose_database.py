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
    check_local_docker()
    name = "lab858_" + secrets.token_hex(8)
    password = secrets.token_urlsafe(32)
    env = {k: v for k, v in os.environ.items() if not k.startswith("COMPOSE_")}
    env.update(LAB_NAME=name, POSTGRES_PASSWORD=password, COMPOSE_DISABLE_ENV_FILE="1")

    def compose(*args):
        return docker("compose", "-p", name, "-f", str(ROOT.parent / "deploy/compose.verify.yaml"),
                      *args, env=env)

    assert not compose("ps", "-aq")
    try:
        compose("up", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "28")
        cid = compose("ps", "-q", "database")
        assert re.fullmatch("[a-f0-9]{64}", cid)
        mounts = json.loads(docker("inspect", "--format", "{{json .Mounts}}", cid))
        assert all(m["Type"] == "tmpfs" for m in mounts)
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
