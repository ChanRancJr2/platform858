"""Offline rejection checks. No broker, downloaded wheel or privileged process is needed."""

import json
from uuid import uuid4

import pytest

from delivery import broker, receiver


def test_independent_transport_dependencies_are_small_pure_locked_wheels():
    rows = json.loads(broker.LOCK.read_bytes())
    wheels = broker.verify_lock(rows)
    assert set(w.name for w in wheels) == broker.NAMES
    assert sum(w.size for w in wheels) < 10 * 1024 * 1024
    assert all(w.filename.endswith("py3-none-any.whl") for w in wheels)
    assert all(w.name not in {"psycopg", "psycopg-binary"} for w in wheels)
    for key, value in [("url", "https://example.invalid/dist.whl"), ("size", -1), ("size", 10485761),
                       ("digest", "0" * 31), ("version", "1;exit"), ("name", "surprise")]:
        invalid = [dict(rows[0], **{key: value}), *rows[1:]]
        with pytest.raises(ValueError):
            broker.verify_lock(invalid)
    with pytest.raises(ValueError):
        broker.verify_lock(rows + [rows[-1]])
    with pytest.raises(ValueError):
        broker.verify_lock(rows[:-1])


def test_restricted_queue_only_accepts_identity_not_payload():
    duty = uuid4()
    assert receiver.reference(str(duty)) == duty
    for value in [None, {}, 2, duty.hex, "pre-" + str(duty), str(duty) + "/2"]:
        with pytest.raises(ValueError):
            receiver.reference(value)


def test_no_existing_broker_or_remote_database(monkeypatch):
    monkeypatch.setenv("REDIS_URL", "unapproved")
    with pytest.raises(ValueError):
        broker.require_local()
    monkeypatch.delenv("REDIS_URL")
    monkeypatch.setenv("CELERY_BROKER_URL", "unapproved")
    with pytest.raises(ValueError):
        broker.require_local()
