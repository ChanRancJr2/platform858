"""W11-SIM 1.0: paired structured replays, no live model, audio, video or tool service."""

from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest
from app.evidence_checks import Control, Lookup, Span, gaps, resolve
from app.w11_rules import compare, load, observe


def cases():
    raw = Path(__file__).with_name("w11_sim.csv").read_text("utf-8-sig")
    return [row["case_id"] for row in load(raw)]


def test_manifest_change_is_blocked():
    raw = Path(__file__).with_name("w11_sim.csv").read_text("utf-8-sig")
    with pytest.raises(ValueError):
        load(raw.replace("K01", "K99"))


def test_w11_paired():
    ids = cases()
    results = {name: {} for name in ids}
    for k in (3, 5):
        for name in ids:
            results[name][k] = observe(name, k)
    compare(ids, results)
    for name, result in results.items():
        print(name, result)
    with pytest.raises(ValueError, match="missing"):
        compare(ids, dict(results, H02={3: results["H02"][3]}))
    with pytest.raises(ValueError, match="changed"):
        compare(ids, dict(results, K03={3: "E3", 5: "E4"}))


def test_intervals_cannot_borrow_tracks_or_versions():
    need = Span("v2", "audio", 10, 18)
    tail = replace(need, start=12)
    assert gaps(need, (tail, replace(need, end=12))) == ()
    for wrong in (replace(need, source_version="v1"), replace(need, track="subtitle")):
        assert gaps(need, (tail, wrong)) == ((10, 12),)
    with pytest.raises(ValueError):
        replace(need, start=18)


def test_tool_return_is_not_authority():
    state = Lookup(Control(1, 1, True), frozenset({"A", "B"}))
    assert resolve(state, "lookup_version", ("A",), lambda _: "B") == ("handoff", None)
