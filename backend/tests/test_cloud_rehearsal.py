from uuid import uuid4

import pytest

from app.cloud_rehearsal import Plan, estimate, reserve, settle


def test_disabled_and_rounded_up():
    assert estimate(Plan()) == 1050
    assert estimate(Plan(max_input=1, max_output=1)) == 2
    with pytest.raises(PermissionError):
        reserve(None, uuid4(), Plan())
    with pytest.raises(ValueError):
        settle(None, uuid4(), True)


@pytest.mark.parametrize("plan", [Plan(model="qwen-plus"), Plan(fixture="student"),
                                   Plan(max_input=True), Plan(max_output=501), Plan(max_input=0)])
def test_unapproved(plan):
    with pytest.raises(ValueError):
        reserve(None, uuid4(), plan, simulate=True)


def test_operator_thresholds():
    from app.cloud_rehearsal import Budget

    policy = Budget(50_000_000, 60, 90)
    assert policy.status(29_999_999) == "ok"
    assert policy.status(30_000_000) == "warn"
    assert policy.status(45_000_000) == "warn"
    assert policy.status(45_000_001) == "blocked"
    for invalid in [(0, 70, 80), (True, 50, 90), (100, 80, 70), (100, 70, 101)]:
        with pytest.raises(ValueError):
            Budget(*invalid)
