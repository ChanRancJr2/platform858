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
