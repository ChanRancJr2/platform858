"""Lexical experiment boundaries. Plain tests do not load third-party analyzers."""
from collections import Counter
from uuid import uuid4

import pytest

from app.lexical import protected, analyze, Policy, score_library
from app.retrieval import Insufficient, Query, fuse


@pytest.mark.parametrize("positive,negative", [
    ("ｆ（ｘ＋４）", "f(x−4)"), ("[-2,3]", "[3,-2]"), ("[2,3)", "[2,3]"),
    ("x-3.5", "x-35"), ("第12题", "第21题"),
])
def test_math_not_flattened(positive, negative):
    assert protected(positive) != protected(negative)
    assert protected("f(x−4)") == protected("ｆ（ｘ－４）")
    assert protected("[ -2，3 ]") == protected("[-2,3]")


def test_dictionary_version_and_no_query_label_leak():
    original = Policy()
    assert original.encoder != Policy(aliases=(("解惑", "释疑"),)).encoder
    assert original.encoder != Policy(words=("招生",)).encoder
    a, b = uuid4(), uuid4()
    q = Query("答疑", (), a, (), "DY")
    docs = {a: Counter(答疑=1), b: Counter(模考=1)}
    assert fuse(docs, {a: .1, b: .2}, q, 5, terms=["答疑"]) == fuse(
        docs, {a: .1, b: .2}, Query("答疑", (), b, (), "DY"), 5, terms=["答疑"])
    with pytest.raises(Insufficient):
        fuse(docs, {a: .1, b: .2}, q, 5, terms=["答疑"], lexical={a: .2})


def test_invalid_library_result_and_unrecognized_text():
    with pytest.raises(Insufficient):
        score_library({1: Counter(a=1)}, ["a"], lambda *a, **kw: None)
    with pytest.raises(Insufficient):
        analyze("  ", Policy(), lambda s: [s])


def test_order_probe_is_stable_and_skips_negation_or_ambiguous_subjects():
    from app.lexical_index import explicit_order
    from app.retrieval import Ranking

    keys = [uuid4() for _ in range(3)]
    tokens = dict(zip(keys, (Counter(模考=1), Counter(答疑=1), Counter(答疑=1)), strict=True))
    ranked = Ranking((), (), tuple(zip(keys, (.3, .2, .1), strict=True)))
    adjusted = explicit_order(ranked, "集中解惑", ["集中", "答疑"], tokens)
    assert adjusted.fused == (*ranked.fused[1:], ranked.fused[0])
    assert explicit_order(ranked, "不含答疑", ["答疑"], tokens) == ranked
    assert explicit_order(ranked, "答疑和模考", ["答疑", "模考"], tokens) == ranked
