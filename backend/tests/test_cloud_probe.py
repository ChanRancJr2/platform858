"""No cloud I/O. Transport fixture also verifies the request boundary."""
from concurrent.futures import ThreadPoolExecutor
import json
import sys

import pytest

from app import cloud_probe as probe
from app.cloud_contracts import CHAT, PASSAGES
from test_cloud_contracts import batch

KEY = "sk-" + "x" * 20


@pytest.fixture
def calls(tmp_path, monkeypatch):
    monkeypatch.setattr(probe, "STATE", tmp_path)
    pending = []

    class Fake:
        def __init__(self, host, timeout):
            assert host == "ws-test.cn-beijing.maas.aliyuncs.com" and timeout == 30

        def request(self, method, path, body, headers):
            assert method == "POST" and headers["Authorization"] == "Bearer " + KEY
            pending.append((path, json.loads(body)))

        def getresponse(self):
            return self

        status = 200

        def read(self, limit):
            assert limit == probe.LIMIT + 1
            if pending[-1][0].endswith("embeddings"):
                return json.dumps(batch()).encode()
            return json.dumps({"id": "sim-chat", "model": CHAT,
                               "choices": [{"message": {"role": "assistant",
                                           "content": PASSAGES[0]}, "finish_reason": "stop"}],
                               "usage": {"total_tokens": 21}}).encode()

        def close(self):
            pass

    monkeypatch.setattr(probe, "HTTPSConnection", Fake)
    yield pending, Fake
    for path in tmp_path.glob("*.jsonl"):
        text = path.read_text()
        assert KEY not in text and "Bearer" not in text and "content" not in text


def run(kind="chat", workspace="ws-test", key=KEY):
    return probe.run_once(kind, workspace, key, free_only_confirmed=True)


def test_default_is_offline(calls, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["probe", "chat"])
    assert probe.main() == 0
    with pytest.raises(ValueError):
        probe.run_once("chat", "ws-test", KEY)
    assert not calls[0]


@pytest.mark.parametrize("key", ["sk-sp-" + "x"*20, "SK-SP-" + "x"*20, "", KEY + "\n"])
def test_reject_before_attempt(calls, key, tmp_path):
    with pytest.raises(ValueError):
        run(key=key)
    assert not list(tmp_path.iterdir()) and not calls[0]


@pytest.mark.parametrize("workspace", ["token-plan", "ws-test.example", "ws-test/other", ""])
def test_no_endpoint_override(calls, workspace):
    with pytest.raises(ValueError):
        run(workspace=workspace)
    assert not calls[0]


def test_both(calls):
    assert run()["status"] == "verified"
    assert run("embedding")["tokens"] == 26
    assert [item[0] for item in calls[0]] == [
        "/compatible-mode/v1/chat/completions", "/compatible-mode/v1/embeddings"]


def test_double_submit(calls):
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(run, ["chat", "chat"]))
    assert sorted(r["status"] for r in results) == ["check_original", "verified"]
    assert len(calls[0]) == 1


@pytest.mark.parametrize("code", [302, 401, 403, 429, 500])
def test_no_retry(calls, code):
    calls[1].status = code
    assert run()["status"] == ("unknown" if code in (302, 500) else "blocked")
    assert run()["status"] == "check_original"
    assert len(calls[0]) == 1


def test_timeout(calls):
    def timeout(self):
        raise TimeoutError(KEY)
    calls[1].getresponse = timeout
    assert run()["status"] == "unknown"
    assert run()["status"] == "check_original"
    assert len(calls[0]) == 1


@pytest.mark.parametrize("fault", ["truncated", "oversize", "echo", "missing_usage"])
def test_bad_success_is_not_an_approval(calls, fault):
    def read(self, limit):
        if fault == "truncated":
            return b"{"
        if fault == "oversize":
            return b" " * limit
        body = batch()
        if fault == "echo":
            body["id"] = KEY
        else:
            del body["usage"]
        return json.dumps(body).encode()

    calls[1].read = read
    receipt = run("embedding")
    assert receipt["status"] == ("usage_unknown" if fault == "missing_usage" else "unknown")
    assert KEY not in json.dumps(receipt)
    assert run("embedding")["status"] == "check_original"


def test_noninteractive_live_refused(calls, monkeypatch):
    from io import StringIO
    monkeypatch.setattr(sys, "argv", ["probe", "chat", "--live"])
    monkeypatch.setattr(sys, "stdin", StringIO("FREE"))
    assert probe.main() == 2
    assert not calls[0]
