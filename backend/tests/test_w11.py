"""W11-SIM 1.0: paired structured replays, no live model, audio, video or tool service."""
import csv
from dataclasses import replace
from hashlib import sha256
from io import StringIO
from pathlib import Path
from unittest.mock import Mock
from uuid import UUID

import pytest

from app.evidence_checks import Control, Lookup, Span, gaps, resolve
from app.retrieval import Document, Query, Insufficient, check_draft, prepare


def cases():
    raw = Path(__file__).with_name("w11_sim.csv").read_text("utf-8-sig")
    # The structured fixtures below are tied to this version. Review them if any row changes.
    assert sha256(raw.encode()).hexdigest() == "b1ae3478d6e8a9b8217a180c9ef4ef1839632006ef959d90f204837d17fe8e3e"
    rows = list(csv.DictReader(StringIO(raw)))
    assert len(rows) == 16 and all(all(row.values()) for row in rows)
    known, held = [{r["source_ref"] for r in rows if r["partition_key"] == part}
                   for part in ("known", "holdout")]
    assert not known & held
    return [row["case_id"] for row in rows]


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
        assert missing == expected
        return f"gap {missing}" if missing else "covered"

    control = Control(7, 7, True)
    if name in {"K11", "H03"}:
        controls = ([control, control, Control(7, 8, True)] if name == "K11"
                    else [Control(7, 7, False)])
        released = [i for i, gate in enumerate(controls, 1) if gate.permits()]
        assert released == ([1, 2] if name == "K11" else [])
        return f"released {released}"

    if name in {"K06", "K07", "K08", "K09", "H04"}:
        tool = Mock(return_value="甲")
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
        assert actual == expected
        if name == "K08":
            assert resolve(replace(state, chosen=True), action, aliases, tool) == ("handoff", None)
            tool.assert_called_once_with(aliases)
        else:
            tool.assert_not_called()
        return f"{actual} calls={tool.call_count}"

    a, b, c = (UUID(int=i) for i in (1, 2, 3))
    feature = (1., 0.)
    if name in {"K04", "K05"}:
        docs = (Document(b, "卷积呈三角形", feature),)
        q = Query("三角", feature, b, (a,), "DY")
        if name == "K05":
            with pytest.raises(Insufficient):
                prepare(docs, q, k)
            return "insufficient"
        draft = prepare((*docs, Document(a, "仅限等宽", (0., 1.))), q, k)
        if rank_probe:
            rank_probe(name, draft, b)
        else:
            assert draft.ranks.fused == ((b, 2/61),)
        assert draft.basis == (a, b) and "仅限等宽，卷积呈三角形" in draft.copy
        return "rank E2 / basis E1 E2"
    if name == "K03":
        docs = (Document(c, "宽2和3，完全重叠平顶[2,3]", feature),
                Document(a, "宽1和3，平顶[1,3]", (0., 1.)))
        draft = prepare(docs, Query("宽2和3平顶", feature, c, (), "DY"), k)
        assert draft.basis == (c,)
        if rank_probe:
            rank_probe(name, draft, c)
        else:
            assert draft.ranks.fused[0][0] == c
        assert "[2,3]" in draft.copy and "[1,3]" not in draft.copy
        return "E3 [2,3]"
    if name == "K12":
        draft = prepare((Document(a, "课程有两节答疑", feature),),
                        Query("答疑 提分30", feature, a, (), "XHS"), k)
        assert draft.basis == (a,) and "两节答疑" in draft.copy and "提分" not in draft.copy
        assert not check_draft(draft, draft.copy+"保证提分30", (a,))
        return "two sessions only"
    if name == "H01":
        # Independent structured arithmetic. No free-text parsing.
        left, right, offset = 0, 1, 4
        docs = (Document(a, f"区间[{left},{right}]", (0., 1.)), Document(b, f"右移{offset}", feature))
        draft = prepare(docs, Query("右移", feature, b, (a,), "ZH"), k)
        assert draft.basis == (a, b) and "区间[0,1]，右移4" in draft.copy
        shifted = left + offset, right + offset
        assert shifted == (4, 5)
        return f"D1 D2 / check {shifted}"
    raise AssertionError("missing scenario")


def test_w11_paired():
    ids = cases()
    results = {name: {} for name in ids}
    for k in (3, 5):
        for name in ids:
            results[name][k] = observe(name, k)
    compare(ids, results)
    for name, result in results.items():
        print(name, result)
    with pytest.raises(ValueError, match="missing"):
        compare(ids, dict(results, H02={3: results["H02"][3]}))
    with pytest.raises(ValueError, match="changed"):
        compare(ids, dict(results, K03={3: "E3", 5: "E4"}))


def test_intervals_cannot_borrow_tracks_or_versions():
    need = Span("v2", "audio", 10, 18)
    tail = replace(need, start=12)
    assert gaps(need, (tail, replace(need, end=12))) == ()
    for wrong in (replace(need, source_version="v1"), replace(need, track="subtitle")):
        assert gaps(need, (tail, wrong)) == ((10, 12),)
    with pytest.raises(ValueError):
        replace(need, start=18)


def test_tool_return_is_not_authority():
    state = Lookup(Control(1, 1, True), frozenset({"A", "B"}))
    assert resolve(state, "lookup_version", ("A",), lambda _: "B") == ("handoff", None)
