"""Reconstruct the separate 86-learner REPLAY-S drill without importing private files."""

from datetime import datetime
from itertools import product

import pytest
from app.learning import InvalidBatch
from app.retest import snapshot

SCOPE = {"group": "REPLAY-S", "version": "1.0"}
PRE = "2026-12-13T00:00:00+08:00"
POST = "2026-12-14T00:00:00+08:00"


def samples():
    rows = []
    variants = ("correct", "wrong", "missing")
    i = 0
    for number, states in zip((23, 15, 22, 5, 3, 6, 5, 5, 2), product(variants, repeat=2), strict=True):
        for _ in range(number):
            i += 1
            student = "S082" if i == 38 else f"RP{i - int(i > 38):03d}"
            for slot, result in zip(("B", "G2"), states, strict=True):
                item = student + "-" + slot
                answered = result != "missing"
                rows.append(
                    {
                        **SCOPE,
                        "round": "R01",
                        "learner": student,
                        "item": item,
                        "slot": slot,
                        "assigned_at": "2026-12-10T09:00:00+08:00",
                        "answered_at": "2026-12-11T10:00:00+08:00" if answered else "",
                        "first_event": item + "-A" if answered else "",
                        "decision": item + "-D1" if answered else "",
                        "result": result,
                        "hint": "unknown",
                    }
                )
    changes = [
        {
            **SCOPE,
            "event_id": eid,
            "decision_id": "C09",
            "item": "S082-G2",
            "first_event": "S082-G2-A",
            "previous_decision": "S082-G2-D1",
            "result": "correct",
            "signed_at": "2026-12-13T09:00:00+08:00",
            "recorded_at": "2026-12-13T09:01:00+08:00",
        }
        for eid in ("E09", "E09", "E10")
    ]
    return rows, changes


def build(rows, changes, slot="G2", end=POST, seen=POST):
    signed = "2026-12-11T11:00:00+08:00"
    export = [dict(row, signed_at=signed, recorded_at=signed) for row in rows]
    return snapshot(
        export,
        changes,
        **SCOPE,
        round_id="R01",
        learners={"S082", *(f"RP{i:03d}" for i in range(1, 86))},
        slot=slot,
        slots=("B", "G2"),
        business_end=datetime.fromisoformat(end),
        record_end=datetime.fromisoformat(seen),
    )


def test_retest_original_and_two_denominators():
    items, changes = samples()
    old = build(items, changes, end=PRE, seen=PRE)
    late = build(items, changes, seen=changes[0]["recorded_at"])
    final = build(items, changes)
    assert old["correct"] == late["correct"] == 33 and not late["changed"]
    assert final["correct"] == 34 and final["wrong"] == 22 and final["changed"] == ["S082-G2"]
    assert final["journal"] == ["apply", "duplicate_event", "duplicate_effect"]
    assert build(items, changes, end=PRE, seen=PRE) == old
    assert build(items, changes[:1])["correct"] == 34
    for stats in [old, final]:
        assert (stats["submitted"], stats["assigned"], stats["missing"], stats["pending"]) == (56, 86, 30, 0)
    assert build(items, changes, "B")["correct"] == 60
    assert build(items, changes, "B")["submitted"] + old["submitted"] == 130


@pytest.mark.parametrize("index,error", [(1, "conflicting_event"), (2, "conflicting_effect")])
def test_retest_rejects_ambiguous_replay(index, error):
    items, changes = samples()
    changes[index]["result"] = "wrong"
    with pytest.raises(InvalidBatch, match=error):
        build(items, changes)


def test_retest_preserves_scope_and_first():
    items, changes = samples()
    with pytest.raises(InvalidBatch, match="incomplete_roster"):
        build(items[1:], changes)
    with pytest.raises(InvalidBatch, match="incomplete_roster"):
        build(items[2:], changes)
    with pytest.raises(InvalidBatch, match="wrong_predecessor"):
        build(items, [dict(changes[0], first_event="S082-B-A")])
    with pytest.raises(InvalidBatch, match="foreign_scope"):
        build(items, [dict(changes[0], group="OTHER")])
    with pytest.raises(InvalidBatch, match="stale_time"):
        build(items, [dict(changes[0], signed_at="2026-12-11T10:05:00+08:00")])
