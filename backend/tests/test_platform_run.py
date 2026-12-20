"""No transport, local secrets, or database access."""
from contextlib import nullcontext
import json

import pytest

from app import beijing_batch as cloud
from app.cloud_contracts import EMBED, CHAT, DIM
from app.platform_run import CASES, encode, extract, facts
from app.retrieval import Insufficient


def reply(case, model, rid):
    obj = {"id": rid, "model": model, "usage": {"total_tokens": 52}}
    if model == EMBED:
        obj["data"] = [{"index": i, "embedding": [1.] * DIM} for i in (2, 0, 1)]
    else:
        obj["usage"]["completion_tokens"] = 12
        obj["choices"] = [{"finish_reason": "stop", "message": {
            "role": "assistant", "content": json.dumps({"facts": facts(case)})}}]
    return obj


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(cloud, "ROOT", tmp_path / "batch")
    monkeypatch.setattr(cloud.cloud_vault, "load", lambda: pytest.fail("no secrets"))
    return cloud.ROOT


def test_closed_batch(isolated, monkeypatch):
    with pytest.raises(PermissionError):
        cloud.Batch()
    assert not isolated.exists()
    batch = cloud.Batch(free_only_confirmed=True)
    with pytest.raises(FileExistsError):
        cloud.Batch(free_only_confirmed=True)
    with pytest.raises(PermissionError):
        batch("K05", CHAT, nullcontext)
    sent = []

    def post(path, payload, gate, state):
        with gate():
            sent.append((path, payload))
        state["http"] = 200
        return reply(state["case"], state["model"], f"test-{len(sent)}")

    monkeypatch.setattr(batch, "_post", post)
    for case in CASES:
        for model in (EMBED, CHAT):
            batch(case, model, nullcontext)
            assert sent[-1] == encode(case, model)
            with pytest.raises(PermissionError):
                batch(case, model, nullcontext)
    assert len(sent) == len(list(isolated.glob("*.jsonl"))) == 6
    assert "[1,3]" not in sent[1][1].decode() and "X2" not in sent[5][1].decode()


@pytest.mark.parametrize("fault", ["timeout", "missing", "truncated", "wrong_model", "bad_id"])
def test_batch_fault(isolated, monkeypatch, fault):
    batch = cloud.Batch(free_only_confirmed=True)

    def post(*args):
        if fault == "timeout":
            raise TimeoutError("not retained")
        obj = reply("K03", EMBED, "test")
        if fault == "missing":
            del obj["usage"]
        if fault == "truncated":
            obj["data"].pop()
        if fault == "wrong_model":
            obj["model"] = CHAT
        if fault == "bad_id":
            obj["id"] = "not retained"
        return obj

    monkeypatch.setattr(batch, "_post", post)
    with pytest.raises(OSError, match="check original"):
        batch("K03", EMBED, nullcontext)
    for model in (EMBED, CHAT):
        with pytest.raises(PermissionError):
            batch("K03", model, nullcontext)
    raw = next(isolated.glob("*.jsonl")).read_text()
    assert "not retained" not in raw and json.loads(raw.splitlines()[-1])["status"] == "unknown"


@pytest.mark.parametrize("fault", ["order", "ref", "duplicate", "claim", "tool", "length", "usage"])
def test_reject_extraction(fault):
    obj = reply("K04", CHAT, "test")
    choice = obj["choices"][0]
    msg = choice["message"]
    rows = facts("K04")
    match fault:
        case "order":
            msg["content"] = json.dumps({"facts": rows[::-1]})
        case "ref":
            msg["content"] = msg["content"].replace("E1", "E3")
        case "duplicate":
            msg["content"] = '{"facts":[],' + msg["content"][1:]
        case "claim":
            msg["content"] = json.dumps({"facts": rows, "post": "保证提分30"})
        case "tool":
            msg["tool_calls"] = ["publish"]
        case "length":
            choice["finish_reason"] = "length"
        case "usage":
            obj["usage"]["completion_tokens"] = True
    with pytest.raises(Insufficient):
        extract("K04", obj)
