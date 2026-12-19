"""D85 session experiment. No application fallback or existing Redis instance."""
import json
import os
import re
import secrets
import time
from hashlib import sha256

import pytest
from redis import Redis, RedisError, WatchError
from redis.backoff import NoBackoff
from redis.retry import Retry

from postgres_lab import docker


@pytest.fixture
def server():
    if os.getenv("APP858_ENV") != "test" or os.getenv("APP858_LAB") != "disposable":
        pytest.fail("explicit disposable lab required")
    if os.getenv("REDIS_URL") or os.getenv("DOCKER_HOST") or docker("context", "show") != "desktop-linux":
        pytest.fail("no external endpoints accepted")
    endpoint = docker("context", "inspect", "desktop-linux", "--format", "{{.Endpoints.docker.Host}}")
    if endpoint != "npipe:////./pipe/dockerDesktopLinuxEngine":
        pytest.fail("unexpected Docker endpoint")
    name = "lab858_redis_" + secrets.token_hex(8)
    secret = secrets.token_urlsafe(32)
    cid = docker(
        "create", "--pull=never", "--name", name, "--publish", "127.0.0.1::6379",
        "--tmpfs", "/data:rw,size=32m", "--env", "LAB_SECRET", "redis:7.4-alpine",
        "sh", "-ec", 'exec redis-server --save "" --appendonly no --requirepass "$LAB_SECRET"',
        env={**os.environ, "LAB_SECRET": secret},
    )
    if not re.fullmatch("[a-f0-9]{64}", cid):
        pytest.fail("Docker did not return a container id")
    try:
        docker("start", cid)
        mounts = json.loads(docker("inspect", "--format", "{{json .Mounts}}", cid))
        assert all(m["Type"] == "tmpfs" for m in mounts)
        address = docker("port", cid, "6379/tcp")
        assert re.fullmatch(r"127\.0\.0\.1:\d+", address)
        with Redis(host="127.0.0.1", port=int(address.split(":")[1]), password=secret,
                   socket_connect_timeout=1, socket_timeout=2, decode_responses=True,
                   retry=Retry(NoBackoff(), 0)) as client:
            deadline = time.monotonic() + 12
            while True:
                try:
                    if client.ping():
                        break
                except RedisError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.1)
            print("Redis", client.info("server")["redis_version"])
            yield client, cid
    finally:
        docker("rm", "--force", "--volumes", cid)
        assert not docker("ps", "-a", "--filter", "id=" + cid, "--quiet")
        print("Removed disposable Redis", name)


def milliseconds(client):
    seconds, micros = client.time()
    return seconds * 1000 + micros // 1000


def issue(client, idle=3000, maximum=6000):
    # Synthetic successful sign-in, with a unique account per experiment.
    epoch = "epoch:" + secrets.token_hex(8)
    session = "session:" + sha256(secrets.token_bytes(32)).hexdigest()
    client.set(epoch, 1)
    now = milliseconds(client)
    absolute = now + maximum
    assert client.set(session, f"1:{absolute}", nx=True, pxat=min(now + idle, absolute))
    return session, epoch


def check(client, keys, renew_ms=None, before_commit=None):
    session, epoch = keys
    try:
        with client.pipeline() as tx:
            tx.watch(session, epoch)
            raw = tx.get(session)
            if not raw or tx.pttl(session) <= 0:
                return "expired"
            version, limit = raw.split(":")
            if tx.get(epoch) != version:
                return "revoked"
            now = milliseconds(tx)
            if now >= int(limit):
                return "expired"
            if before_commit:
                before_commit()
            tx.multi()
            if renew_ms is None:
                tx.exists(session)
            else:
                tx.pexpireat(session, min(now + renew_ms, int(limit)))
            return "active" if tx.execute()[0] else "expired"
    except WatchError:
        return "conflict"
    except RedisError:
        return "unavailable"


def test_lifecycle(server):
    client, _ = server
    keys = issue(client)
    session, epoch = keys
    first = client.pttl(session)
    assert check(client, keys) == "active"
    assert check(client, keys, 60000) == "active"
    limit = int(client.get(session).split(":")[1])
    assert client.pexpiretime(session) == limit
    print("TTL ms before and after capped renewal", first, client.pttl(session))
    assert check(client, keys, 5000, lambda: client.delete(session)) == "conflict"
    assert client.pttl(session) == -2
    assert check(client, keys, 5000) == "expired"
    print("logout won; no resurrection, PTTL = -2")


def test_epoch_change(server):
    client, _ = server
    keys = issue(client)
    assert check(client, keys, 5000, lambda: client.incr(keys[1])) == "conflict"
    assert client.pttl(keys[0]) > 0
    assert check(client, keys) == "revoked"
    print("positive TTL but stale epoch: denied")


def test_expiry(server):
    client, _ = server
    keys = issue(client, idle=150)
    deadline = time.monotonic() + 3
    while client.exists(keys[0]):
        assert time.monotonic() < deadline
        time.sleep(0.02)
    assert check(client, keys) == "expired"
    assert not client.exists(keys[0])


def test_unavailable(server):
    client, cid = server
    keys = issue(client)
    docker("stop", "--time", "3", cid)
    assert check(client, keys) == "unavailable"
    print("stopped Redis: unavailable, no allow")
