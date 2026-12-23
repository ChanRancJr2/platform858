from academy import bank


def test_three_outcomes_and_no_family_repeat():
    items=list(bank.bank())
    normal=bank.solve(items,bank.Blueprint())
    assert normal["status"]=="feasible" and normal["minutes"]==13
    selection=[q for q in items if q["id"] in normal["selected"]]
    assert len({q["family"] for q in selection})==3 and len({q["topic"] for q in selection})==3
    assert bank.solve(items,bank.Blueprint(minutes=2))["status"]=="conflict"
    assert bank.solve(items,bank.Blueprint(total=9))["status"]=="conflict"
    assert bank.solve(items,bank.Blueprint(),limit=0)["status"]=="timeout"


def test_symbolic_arithmetic_and_units():
    assert bank.equivalent("2*(t+1)","2*t+2")
    assert not bank.equivalent("t/t","1")
    assert not bank.equivalent("t**1000","1")
    assert not bank.equivalent("1/0","1")
    assert not bank.equivalent("math.sin(t)","1")
    assert bank.number("12.000001 kHz","12","kHz")
    assert bank.number("12000 Hz","12","kHz")
    assert not bank.number("12 s","12","kHz")


def test_duplicate_detection():
    a=bank.question("sample","number",2)
    b=bank.question("sample","number",2,1)
    assert bank.similar(a,a)["auto_link"]
    match=bank.similar(a,b)
    assert match["candidate"] and not match["same_parameters"] and not match["auto_link"]


def test_min_hash_cannot_authorize_different_formula_or_figure():
    from copy import deepcopy
    source=next(q for q in bank.bank() if q["kind"]=="number" and q["topic"]=="sample")
    other=deepcopy(source)
    other["answer"]["expr"]="1+1"
    check=bank.similar(source,other)
    assert check["candidate"] and not check["formula"] and not check["auto_link"]
    other=deepcopy(source)
    other["attributes"]["figure"]="unrelated-figure"
    assert not bank.similar(source,other)["auto_link"]
