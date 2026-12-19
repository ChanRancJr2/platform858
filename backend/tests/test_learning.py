import csv
from pathlib import Path
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.learning import InvalidBatch, calculate

END = datetime(2026, 12, 13, tzinfo=timezone(timedelta(hours=8)))
PERSON = uuid4()


with Path(__file__).with_name("k024_k30.csv").open(encoding="ascii", newline="") as data:
    EXAMPLE = list(csv.DictReader(data))


def attempt(n, *, person=PERSON):
    r = EXAMPLE[n]
    assert r["student"] == "K024"
    time = r["submitted"]
    return dict(learner=str(person), skill=r["skill"], question=r["question"], task=r["task"],
                seq=int(r["seq"]), submitted=time, recorded=time, verified=True, valid=True,
                hint=r["hint"], marks=[dict(rev=1, signed=time, recorded=time,
                correct=r["correct"] == "1", error=r["error"] or None)])


def count(rows, cutoff=END):
    return calculate(rows, PERSON, "KP-032", END, cutoff)


def test_independent_firsts():
    rows = [attempt(i) for i in range(24)]
    answer = count(rows + [rows[0]])
    assert (answer["correct"], answer["eligible"], answer["rate"]) == (15, 24, 0.625)
    assert answer["errors"] == {"plot":4, "overlap":2, "piece":2, "shift":1}
    assert answer["mastery"] is None
    assert count(list(reversed(rows))) == answer


@pytest.mark.parametrize("hint", ["seen", "unknown"])
def test_do_not_substitute_second_attempt(hint):
    first = dict(attempt(1), hint=hint)
    second = dict(attempt(1), seq=2)
    assert count([second, first])["eligible"] == 0


def test_window_and_signed_cutoff():
    row = attempt(0)
    assert count([row])["eligible"] == 1
    assert count([dict(row, submitted=END.isoformat(), recorded=END.isoformat(), marks=[])])["rate"] is None
    row["marks"].append(dict(rev=2, correct=False, error="plot", signed=END.isoformat(),
                             recorded=END.isoformat()))
    assert count([row])["correct"] == 1
    assert count([row], END + timedelta(hours=1))["correct"] == 0


def test_invalid_first_and_missing_signature():
    first = attempt(1)
    second = dict(first, seq=2)
    assert count([dict(first, valid=False), second])["correct"] == 1
    assert count([dict(first, marks=[]), second])["rate"] is None
    assert count([dict(first, verified=False)])["rate"] is None
    assert count([])["rate"] is None


def test_conflicting_or_mixed_input():
    row = attempt(1)
    for extra in [dict(row, valid=False), dict(row, learner=str(uuid4())),
                  dict(row, skill="other"), dict(row, hint="missing"), dict(row, seq=True)]:
        with pytest.raises(InvalidBatch):
            count([row, extra])



def test_time_bounds_and_sequence_gaps():
    first = attempt(0)
    assert count([first])["eligible"] == 1
    before = (END - timedelta(days=30, seconds=1)).isoformat()
    assert count([dict(first, submitted=before), dict(first, seq=2)])["eligible"] == 0
    at_end = END.isoformat()
    edge = dict(first, submitted=at_end, recorded=at_end,
                marks=[dict(first["marks"][0], signed=at_end, recorded=at_end)])
    assert count([edge], END + timedelta(days=1))["eligible"] == 0
    with pytest.raises(InvalidBatch, match="attempt_sequence"):
        count([dict(first, seq=2)])
