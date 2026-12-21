import json

import httpx
import pytest

from app.main import create_app


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setenv("APP858_ENV", "test")
    monkeypatch.delenv("DATABASE_URL", raising=False)


@pytest.mark.parametrize("value", [None, "", "prod", "demo", "restore"])
def test_unknown_environment_blocks_startup(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("APP858_ENV")
    else:
        monkeypatch.setenv("APP858_ENV", value)
    with pytest.raises(RuntimeError, match="APP858_ENV"):
        create_app()


def test_no_database_in_bootstrap(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://private-test-host")
    with pytest.raises(RuntimeError, match="DATABASE_URL") as error:
        create_app()
    assert "private-test-host" not in str(error.value)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def client():
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as session:
        yield session


@pytest.mark.anyio
async def test_liveness_is_not_readiness(client, capsys):
    live = await client.get("/api/v1/health/live?token=do-not-log")
    ready = await client.get("/api/v1/health/ready?skipPostgresCheck=true")
    assert live.status_code == 200
    assert live.json() == {"status": "alive"}
    assert ready.status_code == 503
    assert ready.json()["error"]["code"] == "UNAVAILABLE"
    assert ready.json()["request_id"] == ready.headers["x-request-id"]
    assert ready.headers["cache-control"] == "no-store"
    assert ready.headers["x-request-id"] != live.headers["x-request-id"]
    logs = capsys.readouterr().err
    assert "do-not-log" not in logs
    assert [json.loads(line)["status"] for line in logs.splitlines()] == [200, 503]


@pytest.mark.anyio
async def test_no_public_docs_or_workspace_files(client):
    for path in ("/docs", "/openapi.json", "/context/当前任务.md", "/api/v1/workbench"):
        response = await client.get(path)
        assert response.status_code == 404


def test_no_rehearsal_access_in_local_mode(monkeypatch):
    monkeypatch.setenv("APP858_ENV", "local")
    with pytest.raises(RuntimeError, match="test-only"):
        create_app(task_access=object())
    with pytest.raises(RuntimeError, match="test-only"):
        create_app(drafts=object())


@pytest.mark.anyio
async def test_request_fails_closed_on_session_store_error(capsys):
    from secrets import token_urlsafe
    from unittest.mock import Mock

    from sqlalchemy.exc import OperationalError

    from app.snapshots import COOKIE, TaskAccess

    engine = Mock()
    engine.begin.side_effect = OperationalError("do-not-expose", {}, RuntimeError())
    access = TaskAccess(engine, {}, None)
    transport = httpx.ASGITransport(app=create_app(task_access=access))
    async with httpx.AsyncClient(transport=transport, base_url="https://lab.test") as client:
        client.cookies.set(COOKIE, token_urlsafe(32))
        result = await client.get("/api/v1/tasks/opaque")
    assert result.status_code == 503
    assert result.json()["error"]["code"] == "UNAVAILABLE"
    assert "do-not-expose" not in result.text + capsys.readouterr().err

@pytest.mark.anyio
async def test_validation_does_not_repeat_private_input(capsys):
    from types import SimpleNamespace

    desk = SimpleNamespace(origin="http://127.0.0.1:8580", academy=None, market=None,
                           sources={}, evaluation=None, studio=None)
    transport = httpx.ASGITransport(app=create_app(desk=desk))
    async with httpx.AsyncClient(transport=transport, base_url=desk.origin) as session:
        for path in ("briefs", "payments", "works/not-an-id/drafts"):
            response = await session.post("/api/v1/" + path, json={"example": "private-note-858"},
                                          headers={"Idempotency-Key": "private-key-858"})
            assert response.status_code == 422
            assert "private-" not in response.text + capsys.readouterr().err
            assert response.headers["cache-control"] == "no-store"


@pytest.mark.anyio
async def test_broken_diagnostic_sink_does_not_erase_http_result(client, monkeypatch):
    import sys
    from unittest.mock import Mock

    sink = Mock()
    sink.write.side_effect = OSError("diagnostic channel unavailable")
    with monkeypatch.context() as failure:
        failure.setattr(sys, "stderr", sink)
        result = await client.get("/api/v1/health/live")
    assert result.status_code == 200 and result.json() == {"status": "alive"}
    assert result.headers["x-diagnostic-status"] == "degraded"
    assert result.headers["x-request-id"]
