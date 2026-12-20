"""METER-05 / BUD-05 synthetic counters. No tokenizer, currency or provider."""
import pytest

from app.metering import Packet, Usage, total, Cost, fits


@pytest.mark.parametrize("mode,values", [
    ("cumulative", (120, 250, 320)), ("delta", (120, 130, 70)), ("final", (320,))
])
def test_sequence_replay_and_late_completion(mode, values):
    packets = [Packet(i, n, i == len(values)) for i, n in enumerate(values, 1)]
    assert total(mode, 400, []) == Usage(400, None, "pending")
    assert total(mode, 400, packets[:-1]).charged == 400
    assert total(mode, 400, packets[::-1] + packets) == Usage(320, 320, "settled")
    if len(values) > 1:
        assert total(mode, 400, packets[::2]) == Usage(400, None, "pending")


@pytest.mark.parametrize("packets", [
    [Packet(1, 250), Packet(1, 260)],
    [Packet(1, 250), Packet(2, 100, True)],
    [Packet(1, 100, True), Packet(2, 250)],
    [Packet(1, 100, True), Packet(1, 100)],
])
def test_contradictions_freeze(packets):
    assert total("cumulative", 400, packets) == Usage(400, None, "conflict")


def test_overage_and_incomplete_stream():
    assert total("final", 400, [Packet(1, 430, True)]) == Usage(430, 430, "overrun")
    assert total("delta", 400, [Packet(3, 450)]) == Usage(450, None, "overrun")
    assert total("final", 400, [Packet(2, 100, True)]).state == "conflict"
    with pytest.raises(ValueError):
        Packet(True, -1)


def test_task_and_step_budget_never_double_counts():
    limits = Cost(5, 4096, 1000), Cost(4, 4096, 600)
    assert fits(limits, (Cost(2, 500, 500), Cost(1, 100, 150)), Cost(1, 100, 400))
    assert not fits(limits, (Cost(3, 600, 820), Cost(2, 200, 470)), Cost(1, 100, 200))
    assert not fits(limits, (Cost(5, 600, 820), Cost(2, 200, 470)), Cost(1, 100, 1))
    assert not fits(limits, (Cost(2, 4096, 1), Cost(1, 1, 1)), Cost(1, 1, 1))


def test_synthetic_expense_rollup_and_missing_receipts():
    from app.metering import expenses, Expense
    roster = dict(C31="model", C32="model", C33="model", C34="evaluation", X1="export", X2="export")
    rows = [("C31",600), ("C31",600), ("C33",300), ("X1",300), ("X2",250), ("C34",400)]
    partial = expenses(roster, rows)
    assert partial["business"] == Expense(1450,frozenset({"C32"}),None)
    full = expenses(roster, rows + [("C32",200)])
    assert {k: v.total_cents for k,v in full.items()} == dict(model=1100, export=550, evaluation=400, business=1650)
    with pytest.raises(ValueError):
        expenses(roster, rows + [("C31",601)])
    with pytest.raises(ValueError):
        expenses(roster, rows + [("X3",100)])
