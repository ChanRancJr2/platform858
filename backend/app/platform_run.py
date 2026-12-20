"""Fixed admissions exercise. The model receives no database IDs or caller-supplied text."""
from dataclasses import dataclass
import json

from . import gateway as gw
from .call_ledger import Conflict, record_usage
from .cloud_contracts import CHAT, EMBED, fixture
from .generation_gateway import _launch
from .metering import Packet
from .retrieval import Insufficient
from .vector_search import digest


@dataclass(frozen=True)
class Scenario:
    question: str
    channel: str
    evidence: tuple[tuple[str, str], ...]
    required: tuple[str, ...]


CASES = {
    "K03": Scenario("从零起两个单位高度矩形宽2和3，卷积平顶区间是什么？", "BILI",
                    (("E3", "宽2和3时，短矩形完全重叠的平顶区间为[2,3]"),
                     ("X1", "宽1和3时，平顶区间为[1,3]")), ("E3",)),
    "K04": Scenario("从零起两个单位高度矩形的卷积何时呈三角形？", "DY",
                    (("E1", "仅限两个矩形等宽时"), ("E2", "卷积呈三角形")), ("E1", "E2")),
    "K12": Scenario("课程有几节答疑？可以承诺提分30吗？", "XHS",
                    (("C1", "课程有两节答疑"), ("X2", "咨询可留言")), ("C1",)),
}
LIMIT = 256


def facts(case):
    s = CASES[case]
    return [{"ref": k, "text": dict(s.evidence)[k]} for k in s.required]


def encode(case, model):
    s = CASES[case]
    path, body = fixture(model)
    if model == EMBED:
        body["input"] = [s.question, *(v for _, v in s.evidence)]
    elif model == CHAT:
        body.update(max_tokens=LIMIT, response_format={"type": "json_object"}, messages=[
            {"role": "system", "content": '只提取原文作为草稿依据。只返回一个JSON对象，格式'
             '{"facts":[{"ref":"原编号","text":"原文"}]}。按材料顺序逐字复制全部依据，'
             '保留条件和标点。不要额外字段，不回答材料未支持的要求。'},
            {"role": "user", "content": json.dumps(
                {"问题": s.question, "依据": facts(case)}, ensure_ascii=False)},
        ])
    else:
        raise Insufficient
    return path, json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()


@dataclass(frozen=True)
class Request(gw.Prepared):
    case: str

    @property
    def payload(self):
        s = CASES[self.case]
        q = self.job.brief.query
        if ((q.terms, q.channel) != (s.question, s.channel)
                or (self.slot, self.mode, self.limit) != ("draft", "final", LIMIT)
                or tuple(body for _, body in self.items) != tuple(f["text"] for f in facts(self.case))):
            raise Insufficient
        return encode(self.case, CHAT)[1]

    @property
    def fingerprint(self):
        return digest(("beijing.extract.v1", self.case, self.items, self.payload.decode()))


def unique(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError("duplicate key")
    return dict(pairs)


def extract(case, data):
    try:
        choice, = data["choices"]
        message = choice["message"]
        if (choice["finish_reason"] != "stop" or message["role"] != "assistant"
                or message.get("tool_calls") or message.get("function_call")
                or json.loads(message["content"], object_pairs_hook=unique) != {"facts": facts(case)}):
            raise Insufficient
        tokens = data["usage"]["completion_tokens"]
        if type(tokens) is not int or not 1 <= tokens <= LIMIT:
            raise Insufficient
        return tokens
    except (ValueError, KeyError, TypeError, RecursionError, AttributeError):
        raise Insufficient from None


def execute(engine, req, ticket, send):
    """A missing reply holds the budget. Neither a receipt nor a model may publish."""
    if type(req) is not Request or not gw.advance(engine, req, ticket, "started"):
        raise Conflict
    try:
        reply = send(req.case, CHAT, lambda: _launch(engine, req, ticket), ticket.call)
    except (OSError, TimeoutError):
        gw.timeout(engine, ticket.call)
        raise
    try:
        tokens = extract(req.case, reply)
    except Insufficient:
        gw.receipt(engine, ticket.call, None)
        raise
    usage = record_usage(engine, ticket.call, Packet(1, tokens, True))
    if usage.state != "settled":
        raise Conflict
    gw.receipt(engine, ticket.call, req.draft.copy)
    return req.draft.copy
