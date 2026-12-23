from academy import data
from academy.data import normalize,split,messages


def test_permissions_and_day_boundary():
    raw=list(messages())
    clean=normalize(raw)
    assert len(raw)==27 and len(clean)==24
    assert all("模拟考生" not in str(x) and "alias" not in x for x in clean)
    cases=split(clean)
    assert len(cases)==8 and {c["outcome"] for c in cases}=={"won","lost","unknown"}
    assert all(len(row["dialogue"])==3 for row in cases)
    assert not any("outcome" in str(r["dialogue"]) for r in cases)


def test_denied_duplicate_wins():
    raw=list(messages())
    raw.append(dict(raw[0],granted=False))
    assert all(row["message_id"]!=raw[0]["message_id"] for row in normalize(raw))


def test_semantic_grouping_requires_every_pair_and_matching_stage():
    examples=[dict(id=str(i),stage="基础" if i<3 else "强化",concern="时间安排") for i in range(4)]
    groups=data.cluster_questions(examples,[[1,0],[.8,.6],[.28,.96],[1,0]])
    assert [g["ids"] for g in groups]==[["0","1"],["2"],["3"]]
    assert groups[0]["min_similarity"]==.8 and groups[1]["min_similarity"] is None
    assert data.cluster_questions([],[])==[]
