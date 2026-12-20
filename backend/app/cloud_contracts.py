"""Beijing cloud protocol rehearsal. Fixed synthetic inputs only. No transport or keys."""
from dataclasses import dataclass
from math import isfinite

from .retrieval import Insufficient
from .vector_search import float32

EMBED = "text-embedding-v4"
CHAT = "qwen-flash"
RERANK = "qwen3-rerank"
DIM = 512
ENCODER = f"sim:cn-beijing:{EMBED}:{DIM}:float:v1"
QUESTION = "合成课程有几节答疑？"
PASSAGES = ("合成课程有两节答疑。", "合成课程每周三上课。")


def fixture(model):
    """No arbitrary text or endpoint. A successful probe never enables another model."""
    if model == EMBED:
        return "/compatible-mode/v1/embeddings", {
            "model": EMBED, "input": [QUESTION, *PASSAGES],
            "dimensions": DIM, "encoding_format": "float",
        }
    if model == RERANK:
        return "/api/v1/services/rerank/text-rerank/text-rerank", {
            "model": RERANK, "input": {"query": QUESTION, "documents": list(PASSAGES)},
            "parameters": {"top_n": 2, "return_documents": False},
        }
    if model == CHAT:
        return "/compatible-mode/v1/chat/completions", {
            "model": CHAT, "enable_thinking": False, "enable_search": False,
            "max_tokens": 64, "stream": False,
            "messages": [{"role": "user", "content": QUESTION + "仅原样返回依据：" + PASSAGES[0]}],
        }
    raise Insufficient


@dataclass(frozen=True)
class Receipt:
    request_id: str
    model: str
    result: tuple
    tokens: int | None


def _rows(rows, count):
    if type(rows) is not list or len(rows) != count:
        raise Insufficient
    indexes = [r["index"] for r in rows]
    if any(type(i) is not int for i in indexes) or set(indexes) != set(range(count)):
        raise Insufficient
    return indexes


def _vectors(data):
    _rows(data, 3)
    vectors = []
    for row in sorted(data, key=lambda r: r["index"]):
        values = row["embedding"]
        if (type(values) is not list or len(values) != DIM
                or any(type(x) not in (int, float) or not isfinite(x) for x in values)):
            raise Insufficient
        vectors.append(float32(values, DIM))
    return tuple(vectors)


def verify(model, body):
    """Bind replies to the expected request profile. Missing usage stays unknown."""
    try:
        fixture(model)
        if not isinstance(body, dict) or "error" in body or body.get("model", model) != model:
            raise Insufficient
        key = body["request_id" if model == RERANK else "id"]
        if type(key) is not str or not 1 <= len(key) <= 128 or not key.isprintable():
            raise Insufficient
        if model == EMBED:
            result = _vectors(body["data"])
        elif model == RERANK:
            rows = body["output"]["results"]
            indexes = _rows(rows, 2)
            scores = [r["relevance_score"] for r in rows]
            if (any(type(x) not in (int, float) or not 0 <= x <= 1 for x in scores)
                    or scores != sorted(scores, reverse=True)):
                raise Insufficient
            result = tuple(indexes)
        else:
            choice, = body["choices"]
            msg = choice["message"]
            if (choice["finish_reason"] != "stop" or msg["role"] != "assistant"
                    or msg.get("tool_calls") or msg.get("function_call")
                    or msg["content"] != PASSAGES[0]):
                raise Insufficient
            result = (msg["content"],)
        usage = body.get("usage") or {}
        tokens = usage.get("total_tokens")
        if tokens is not None and (type(tokens) is not int or tokens <= 0):
            raise Insufficient
        return Receipt(key, model, result, tokens)
    except (KeyError, ValueError, OverflowError, AttributeError, TypeError):
        raise Insufficient from None
