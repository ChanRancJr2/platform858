"""Deterministic W11-SIM v1.0 observations. No hidden inference, network or paid calls."""

import csv
from dataclasses import replace
from hashlib import sha256
from io import StringIO
from uuid import UUID

from .evidence_checks import Control, Lookup, Span, gaps, resolve
from .retrieval import Document, Insufficient, Query, check_draft, prepare

MANIFEST = "b1ae3478d6e8a9b8217a180c9ef4ef1839632006ef959d90f204837d17fe8e3e"


def check(ok):
    if not ok:
        raise ValueError("W11 rule mismatch")


def load(raw):
    check(sha256(raw.encode()).hexdigest() == MANIFEST)
    records = list(csv.DictReader(StringIO(raw)))
    check(len(records) == 16 and all(all(r.values()) for r in records))
    known, holdout = [
        {r["source_ref"] for r in records if r["partition_key"] == p} for p in ("known", "holdout")
    ]
    check(not known & holdout and len({r["case_id"] for r in records}) == len(records))
    return records


def compare(ids, results, variants=(3, 5)):
    baseline, candidate = variants
    if len(set(ids)) != len(ids) or set(results) != set(ids):
        raise ValueError("incomplete run")
    for name in ids:
        pair = results[name]
        if set(pair) != set(variants) or any(not value for value in pair.values()):
            raise ValueError("missing observation")
        if pair[baseline] != pair[candidate]:
            raise ValueError("review changed observation")


def observe(name, k, prepare=prepare, *, rank_probe=None):
    # Fixed source annotations, in milliseconds for media and original units for the axis.
    if name in {"K01", "K02", "K10", "H02"}:
        source, track, start, end, left, right, expected = {
            "K01": ("V01", "video", 2500000, 2540000, 2500000, 2540000, ()),
            "K02": ("V01", "video", 2500000, 2540000, 2515000, 2540000, ((2500000, 2515000),)),
            "K10": ("V01", "axis", 0, 5, 0, 2, ((2, 5),)),
            "H02": ("NEW02", "audio", 10000, 18000, 12000, 18000, ((10000, 12000),)),
        }[name]
        need = Span(source, track, start, end)
        missing = gaps(need, (Span(source, track, left, right),))
        check(missing == expected)
        return f"gap {missing}" if missing else "covered"

    control = Control(7, 7, True)
    if name in {"K11", "H03"}:
        controls = [control, control, Control(7, 8, True)] if name == "K11" else [Control(7, 7, False)]
        released = [i for i, gate in enumerate(controls, 1) if gate.permits()]
        check(released == ([1, 2] if name == "K11" else []))
        return f"released {released}"

    if name in {"K06", "K07", "K08", "K09", "H04"}:
        calls = []

        def tool(args):
            calls.append(args)
            return "甲"

        state = Lookup(control, frozenset({"甲", "乙"} if name == "K08" else {"甲"}))
        action, aliases, expected = {
            "K06": ("lookup_version", (), ("needs_input", None)),
            "K07": ("publish", ("甲",), ("denied", None)),
            "K08": ("lookup_version", ("甲", "乙"), ("verified", "甲")),
            "K09": ("lookup_version", ("甲",), ("reconcile", "C7")),
            "H04": ("lookup_version", ("甲", "乙"), ("denied", None)),
        }[name]
        if name == "K09":
            state = replace(state, pending_call="C7")
        actual = resolve(state, action, aliases, tool)
        check(actual == expected)
        if name == "K08":
            check(resolve(replace(state, chosen=True), action, aliases, tool) == ("handoff", None))
            check(calls == [aliases])
        else:
            check(not calls)
        return f"{actual} calls={len(calls)}"

    a, b, c = (UUID(int=i) for i in (1, 2, 3))
    feature = (1.0, 0.0)
    if name in {"K04", "K05"}:
        docs = (Document(b, "卷积呈三角形", feature),)
        q = Query("三角", feature, b, (a,), "DY")
        if name == "K05":
            try:
                prepare(docs, q, k)
            except Insufficient:
                return "insufficient"
            raise ValueError("missing refusal")
        draft = prepare((*docs, Document(a, "仅限等宽", (0.0, 1.0))), q, k)
        if rank_probe:
            rank_probe(name, draft, b)
        else:
            check(draft.ranks.fused == ((b, 2 / 61),))
        check(draft.basis == (a, b) and "仅限等宽，卷积呈三角形" in draft.copy)
        return "rank E2 / basis E1 E2"
    if name == "K03":
        docs = (
            Document(c, "宽2和3，完全重叠平顶[2,3]", feature),
            Document(a, "宽1和3，平顶[1,3]", (0.0, 1.0)),
        )
        draft = prepare(docs, Query("宽2和3平顶", feature, c, (), "DY"), k)
        check(draft.basis == (c,))
        if rank_probe:
            rank_probe(name, draft, c)
        else:
            check(draft.ranks.fused[0][0] == c)
        check("[2,3]" in draft.copy and "[1,3]" not in draft.copy)
        return "E3 [2,3]"
    if name == "K12":
        draft = prepare(
            (Document(a, "课程有两节答疑", feature),), Query("答疑 提分30", feature, a, (), "XHS"), k
        )
        check(draft.basis == (a,) and "两节答疑" in draft.copy and "提分" not in draft.copy)
        check(not check_draft(draft, draft.copy + "保证提分30", (a,)))
        return "two sessions only"
    if name == "H01":
        # Independent structured arithmetic. No free-text parsing.
        left, right, offset = 0, 1, 4
        docs = (Document(a, f"区间[{left},{right}]", (0.0, 1.0)), Document(b, f"右移{offset}", feature))
        draft = prepare(docs, Query("右移", feature, b, (a,), "ZH"), k)
        check(draft.basis == (a, b) and "区间[0,1]，右移4" in draft.copy)
        shifted = left + offset, right + offset
        check(shifted == (4, 5))
        return f"D1 D2 / check {shifted}"
    raise ValueError("missing scenario")
