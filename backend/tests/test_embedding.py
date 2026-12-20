"""Local file, vector and admission guards. These tests must run without ML packages."""
from dataclasses import asdict, replace
from math import inf, nan
from uuid import uuid4

import pytest

from app.bge import MANIFEST, Bge, DIM, ENCODER, checked, verify
from app.retrieval import Document, Insufficient
from app.vector_search import digest, pin


def test_missing_or_substituted_model_fails_before_import(tmp_path):
    with pytest.raises(Insufficient):
        Bge(tmp_path)
    for name in MANIFEST["files"]:
        (tmp_path / name).write_text("{}", encoding="utf8")
    with pytest.raises(Insufficient):
        verify(tmp_path)


@pytest.mark.parametrize("bad", [(), (0.,)*DIM, (2.,)*DIM, (inf,)*DIM, (nan,)*DIM])
def test_invalid_embedding(bad):
    with pytest.raises(Insufficient):
        checked(bad)


def test_index_binds_source_and_derived_values_independently():
    raw = Document(uuid4(), "仅限本期", ())
    ref = uuid4()
    members = ((raw.chunk, None, None, ref, digest(asdict(raw))),)
    doc = replace(raw, vector=(1.,) + (0.,)*(DIM-1))
    first = pin(members, {ref: doc}, ENCODER, DIM)
    other = pin(members, {ref: replace(doc, vector=doc.vector[::-1])}, ENCODER, DIM)
    assert other.inventory_digest == first.inventory_digest
    assert other.feature_digest != first.feature_digest
    for invalid in (replace(doc, body="另一期"), replace(doc, vector=(2.,)*DIM)):
        with pytest.raises(Insufficient):
            pin(members, {ref: invalid}, ENCODER, DIM)
    with pytest.raises(Insufficient):
        pin(members, {ref: doc}, "synthetic-2d.v1", DIM)


def test_math_probe_cannot_promote_a_lower_score_or_expand_top_k():
    from app.math_ties import markers, rerank
    from app.retrieval import Ranking

    a, b, c = sorted(uuid4() for _ in range(3))
    signatures = {a: markers("f(x+4)"), b: markers("f(x-4)"), c: markers("f(x-4)")}
    equal = Ranking((), (), ((a, .1), (b, .1)))
    for q in ("f(x-4)", "f(x−4)", "ｆ（ｘ－４）"):
        assert rerank(equal, q, signatures).fused == ((b, .1), (a, .1))
    unequal = replace(equal, fused=((a, .2), (b, .1)))
    assert rerank(unequal, "f(x-4)", signatures) == unequal
    assert rerank(equal, "无数字", signatures) == equal
