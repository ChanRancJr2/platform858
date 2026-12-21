from dataclasses import replace

import pytest
from app.course import chapters, related, remap, vtt
from app.evidence_checks import Control, Span
from app.media_review import parse_vtt
from app.retrieval import Insufficient
from tests.course_lab import CUTS
from tests.course_sources import LESSONS, boards

OK = Control(1, 1, True)


def test_cross_course_context():
    first = chapters(
        "V-01", [(2500, 2515, "卷积", (2, 2)), (2515, 2540, "卷积", (2, 2)), (2540, 2570, "卷积", (2, 3))], OK
    )
    second = chapters("V-02", [(480, 510, "卷积", (2, 2)), (510, 540, "卷积", (1, 3))], OK)
    assert first[0].cuts == (2500, 2515)
    assert first[0].missing([Span("V-01", "picture", 2515, 2540), Span("V-02", "picture", 2500, 2515)]) == (
        (2500, 2515),
    )
    assert first[0].missing([Span("V-01", "picture", 2500, 2540)]) == ()
    assert [(a.start, b.start) for a, b, m in related(first + second) if m == "similar"] == [(2500, 480)]
    assert [first[1].highlight, second[1].highlight] == ["平顶 [2,3]", "平顶 [1,3]"]
    with pytest.raises(Insufficient):
        chapters("V-01", [], replace(OK, current=3))
    with pytest.raises(ValueError):
        chapters("V-01", [(1, 4, "x", (1, 1)), (3, 6, "x", (1, 1))], OK)


def test_voice_guard():
    voice = parse_vtt("V-02", "voice", vtt([(512000, 516080, "完整横轴")]))
    with pytest.raises(ValueError, match="speech cut"):
        remap(voice, "V-02", [(510000, 516000)])
    with pytest.raises(Insufficient):
        remap(voice, "V-01", [(510000, 517000)])
    assert remap(voice, "V-02", [(480000, 487000), (510000, 517000)]) == [(9000, 13080, "完整横轴")]


@pytest.mark.parametrize("key", CUTS)
def test_shots(key):
    name, edits, *_ = CUTS[key]
    duration, shots, voices = LESSONS[name]
    assert all(k in boards() for _, k in shots)
    assert all(0 <= a < b <= duration and (name != "V-01" or b <= 2570) for a, b in edits)
    voice = parse_vtt(name, "voice", vtt([(t * 1000, t * 1000 + [3840, 4080][i], "line") for t, i in voices]))
    cues = remap(voice, name, [(a * 1000, b * 1000) for a, b in edits])
    assert len(cues) == (0 if key.endswith("r1") else 2)


def test_mkt_rev01():
    from datetime import datetime, timedelta
    from app.windows import Observation, compare

    first = datetime.fromisoformat("2026-12-07T10:00:00+08:00")
    hour = timedelta(hours=1)
    now = first + 72 * hour
    a = Observation(
        first,
        now,
        now + hour,
        tuple((str(i), first + i * 5 * hour) for i in range(12)) + (("0", first + hour), ("end", now)),
    )
    b = Observation(
        first + 48 * hour, now, now + hour, tuple((str(i), first + (48 + i) * hour) for i in range(7))
    )
    assert a.count(72, now) == ("ready", 12)
    assert compare(a, b, now)[24] == dict(states=["ready", "ready"], counts=[5, 7], cost_known=False)
    assert compare(a, b, now)[72]["counts"] is None
    assert compare(a, replace(b, through=now - hour), now)[24]["states"] == ["ready", "incomplete"]
    assert compare(a, b, now + hour)[24]["counts"] is None
    assert replace(b, consulted=(("start", b.published), ("end", now))).count(24, now) == ("ready", 1)
