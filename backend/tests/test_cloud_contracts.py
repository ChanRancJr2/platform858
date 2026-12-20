"""Offline synthetic provider contracts. No cloud credentials."""
import pytest

from app import cloud_contracts as cloud
from app.bge import Bge, ENCODER
from app.local_process import CpuRunner, ProcessFault
from app.retrieval import Insufficient


def test_no_local_runtime(tmp_path):
    with pytest.raises(Insufficient, match="local_inference_disabled"):
        Bge(tmp_path)
    with pytest.raises(ProcessFault, match="local_inference_disabled"):
        CpuRunner(tmp_path)
    with pytest.raises(Insufficient):
        cloud.fixture("local")


def batch():
    return {"model": cloud.EMBED, "id": "sim-e", "usage": {"total_tokens": 26},
            "data": [{"index": i, "embedding": [1.0 if i != 2 else 0.0, float(i == 2)]
                      + [0.0] * (cloud.DIM - 2)} for i in (2, 0, 1)]}


def test_embedding():
    path, body = cloud.fixture(cloud.EMBED)
    assert path.endswith("/embeddings") and body["dimensions"] == 512
    receipt = cloud.verify(cloud.EMBED, batch())
    query, first, second = receipt.result
    assert query == first != second and cloud.ENCODER != ENCODER and receipt.tokens == 26


@pytest.mark.parametrize("bad", [[], [0.0]*512, [float("nan")]*512, [True]*512, ["1"]*512])
def test_bad_vector(bad):
    reply = batch()
    reply["data"][1]["embedding"] = bad
    with pytest.raises(Insufficient):
        cloud.verify(cloud.EMBED, reply)


@pytest.mark.parametrize("index", [0, 1, 3, False])
def test_bad_batch(index):
    reply = batch()
    reply["data"][0]["index"] = index
    with pytest.raises(Insufficient):
        cloud.verify(cloud.EMBED, reply)


def test_no_promise_or_tool():
    _, body = cloud.fixture(cloud.CHAT)
    assert body["enable_search"] is False and "tools" not in body
    message = {"role": "assistant", "content": cloud.PASSAGES[0]}
    reply = {"id": "sim-c", "model": cloud.CHAT,
             "choices": [{"message": message, "finish_reason": "stop"}]}
    assert cloud.verify(cloud.CHAT, reply).tokens is None
    for change in ({"tool_calls": ["publish"]}, {"content": "保证提分30"}, {"role": "user"}):
        reply["choices"][0]["message"] = message | change
        with pytest.raises(Insufficient):
            cloud.verify(cloud.CHAT, reply)


def test_rerank_scope():
    _, body = cloud.fixture(cloud.RERANK)
    assert body["parameters"]["return_documents"] is False
    rows = [{"index": 1, "relevance_score": .9}, {"index": 0, "relevance_score": .2}]
    reply = {"request_id": "sim-r", "output": {"results": rows}}
    assert cloud.verify(cloud.RERANK, reply).result == (1, 0)
    for index in (1, -1, 2):
        rows[1]["index"] = index
        with pytest.raises(Insufficient):
            cloud.verify(cloud.RERANK, reply)
