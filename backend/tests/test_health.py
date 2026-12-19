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
