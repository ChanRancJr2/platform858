"""D84. Progress only, no recommendations, capabilities or mutable job handles."""
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.progress import events, mark


@pytest.fixture
def anyio_backend():
    return "asyncio"


def test_cursor_tracks_same_revision_state_without_exposing_body():
    task = uuid4()
    a = mark(task, 2, "draft", "first")
    assert a == mark(task, 2, "draft", "first")
    assert a != mark(task, 2, "draft", "second")
    assert a != mark(task, 2, "review", "first")
    assert a != mark(uuid4(), 2, "draft", "first")
    assert set(a) == {"task_id", "revision", "cursor"}
    assert not any(x in json.dumps(a) for x in ("draft", "first"))


@pytest.mark.anyio
async def test_stream_rechecks_and_coalesces_a_skipped_revision():
    task = uuid4()
    first = mark(task, 1, "open")
    third = mark(task, 3, "changed")
    readings = [first, first, third, HTTPException(404, "restricted")]

    def current():
        v = readings.pop(0)
        if isinstance(v, Exception):
            raise v
        return v

    async def connected():
        return False

    request = SimpleNamespace(is_disconnected=connected)
    out = [chunk async for chunk in events(request, current, interval=0, limit=4)]
    assert len(out) == 3
    for data, expected, name in zip(out[:2], (first, third), ("ready", "changed"), strict=True):
        event = dict(line.split(": ", 1) for line in data.strip().splitlines())
        assert event["event"] == "task." + name and event["id"] == expected["cursor"]
        assert json.loads(event["data"]) == expected
    assert out[2] == "event: access.lost\ndata: {}\n\n"
    assert not readings


@pytest.mark.anyio
async def test_disconnect_and_slow_reader_do_not_queue_work():
    task = uuid4()
    calls = []

    def read():
        calls.append(1)
        return mark(task, len(calls), "changed")

    async def gone():
        return len(calls) > 0

    stream = events(SimpleNamespace(is_disconnected=gone), read, interval=0, limit=4)
    assert "task.ready" in await anext(stream)
    assert calls == [1]
    with pytest.raises(StopAsyncIteration):
        await anext(stream)
    assert calls == [1]


@pytest.mark.anyio
async def test_stream_ends_on_unverifiable_session():
    def current():
        raise HTTPException(503, "internal reason")

    async def connected():
        return False

    out = [chunk async for chunk in events(SimpleNamespace(is_disconnected=connected), current,
                                          interval=0, limit=2)]
    assert out == ["event: task.unavailable\ndata: {}\n\n"]
