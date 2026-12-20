"""Synthetic 858 / P06-FLOW 1.0 / 2026-12-19. No model weights."""
from dataclasses import replace
from uuid import UUID

import pytest

from app.retrieval import Document, Query, rank, prepare, Insufficient, check_draft

E1, E2, E3 = [UUID(int=i) for i in (1, 2, 3)]
condition = Document(E1, "两矩形等宽", (0., 1.))
result = Document(E2, "卷积呈三角形", (1., 0.))
noise = Document(E3, "宽度不同有平顶", (0., 1.))
query = Query("三角形", (1., 0.), E2, (E1,), "DY")


def test_rank_is_not_the_input_manifest():
    draft = prepare((noise, result, condition), query, k=1)
    assert draft.ranks.fused == ((E2, 2/61),)
    assert draft.basis == (E1, E2)
    assert "两矩形等宽" in draft.copy and draft.copy.index("等宽") < draft.copy.index("三角形")
    assert check_draft(draft, draft.copy, draft.basis)
    assert not check_draft(draft, draft.copy + "保证提分30", draft.basis)
    assert not check_draft(draft, draft.copy, (E2, E1))


def test_missing_prerequisite_or_wrong_target():
    with pytest.raises(Insufficient):
        prepare((result, noise), query)
    with pytest.raises(Insufficient):
        prepare((condition, noise), query)
    with pytest.raises(Insufficient):
        prepare((condition, noise, result), replace(query, target=E3), k=1)


def test_lexical_and_cosine_are_independent():
    other = replace(condition, body="等宽", vector=(1., 0.))
    match = replace(result, vector=(0., 1.))
    scores = rank((match, other), query, 5)
    assert scores.lexical[0][0] == E2 and scores.cosine[0][0] == E1
    assert scores.fused == ((E1, 1/61), (E2, 1/61))
    assert rank((other, match), query, 5) == scores


@pytest.mark.parametrize("vector", [(), (1.,), (0., 0.), (float("nan"), 1.), (float("inf"), 0.)])
def test_bad_features_fail_closed(vector):
    with pytest.raises(Insufficient):
        rank((replace(result, vector=vector),), query, 5)


def test_no_duplicates_empty_search_or_unsupported_channel():
    for docs in ((), (result, result), (replace(noise, vector=(-1., 0.)),)):
        with pytest.raises(Insufficient):
            rank(docs, query, 5)
    with pytest.raises(Insufficient):
        prepare((condition, result), replace(query, channel="publish"))


def test_fourth_rank_falls_out_of_top_three():
    docs = tuple(Document(UUID(int=i), f"第{i}组答疑", (1., float(i))) for i in range(1, 6))
    q = Query("答疑", (1., 0.), docs[3].chunk, (), "WX")
    with pytest.raises(Insufficient):
        prepare(docs, q, k=3)
    draft = prepare(docs, q, k=5)
    assert draft.ranks.fused[3] == (q.target, 2/64)
    assert draft.basis == (q.target,) and "第4组答疑" in draft.copy


def test_character_overlap_is_not_a_required_condition():
    assert E1 in dict(rank((condition, result), query, 5).lexical)
    assert E1 not in dict(rank((condition, result), replace(query, terms="三角"), 5).lexical)
    for channel in ("XHS", "DY", "WX", "ZH", "BILI"):
        draft = prepare((condition, result), replace(query, terms="三角", channel=channel))
        assert draft.basis == (E1, E2) and "两矩形等宽，卷积呈三角形" in draft.copy
