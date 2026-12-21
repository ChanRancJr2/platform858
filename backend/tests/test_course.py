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

@pytest.mark.parametrize("fault", ["missing", "alien", "changed", "storyboard", "metadata"])
def test_checkpoint_rejects_incomplete_batch_before_copy(tmp_path, fault):
    import json

    from tests import course_lab as course

    source = tmp_path / "V-01.mp4"
    source.write_bytes(b"synthetic")
    source.with_suffix(".json").write_text("{}", encoding="utf8")
    prior, target = tmp_path / "prior", tmp_path / "target"
    prior.mkdir()
    target.mkdir()
    keys = [key for key, entry in CUTS.items() if entry[0] == source.stem]
    report = {
        "assets": {"V-01": {"chapters": []}},
        "cuts": {key: {"source": "V-01", "duration": 10} for key in keys},
    }
    # Build the inventory independently of the producer's checkpoint code.
    paths = {"V-01-clean.mp4", "V-01.vtt", "V-01.m4a", "V-01-picture.mp4", "V-01.log"}
    paths.update(f"V-01-{at}.png" for at, _ in LESSONS["V-01"][1])
    for key in keys:
        paths.update({key + ext for ext in (".mp4", ".vtt", "-heading.txt", "-prompt.txt")})
        paths.add(key + "-3.png")
        elapsed = 0
        for n, (a, b) in enumerate(CUTS[key][1]):
            paths.add(f"{key}-{elapsed}.png")
            elapsed += b - a
            if key.startswith("DY"):
                paths.update((key + "-label.txt", f"{key}-{n}.txt"))
        report["cuts"][key]["duration"] = elapsed
    assert len(paths) == 54
    for filename in sorted(paths):
        (prior / filename).write_bytes(filename.encode())
    course.checkpoint(prior, "V-01", source, report)
    path = prior / "V-01-complete.json"
    data = json.loads(path.read_text("utf8"))
    if fault == "missing":
        del data["outputs"]["V-01.m4a"]
    elif fault == "alien":
        extra = prior / "V-02.mp4"
        extra.write_bytes(b"unrelated")
        data["outputs"][extra.name] = course.digest(extra)
    elif fault == "changed":
        (prior / list(data["outputs"])[-1]).write_bytes(b"corrupt")
    elif fault == "storyboard":
        data["cuts"]["DY-B"]["duration"] = 19
    else:
        data["stats"]["chapters"] = ["bad"]
    if fault != "metadata":
        # The summary alone is insufficient. Independently enforce the recipe and every output.
        data.pop("checksum")
        data["checksum"] = course._summary_digest(data)
    path.write_text(json.dumps(data), encoding="utf8")
    with pytest.raises(ValueError):
        course.restore(target, prior, "V-01", source, {"assets": {}, "cuts": {}})
    assert not list(target.iterdir())


def test_speech_envelope_and_unmarked_sound_are_separate():
    from tests.course_audit import align, activity

    original = [0, 2, 1, 0, 4, 5, 0, 1, 0, 0] * 3
    # Restrict shifts to less than the period of this synthetic signal.
    delay, ratio = align(original, [0, 0] + original[:-2], maximum=4)
    assert delay == 40 and ratio > 0.99
    with pytest.raises(ValueError, match="no speech"):
        align(original, [0] * len(original))
    assert activity("silence_start: 0\nsilence_end: 2.12\nsilence_start: 4.2\nsilence_end: 5", 5,
                    [(2000, 4500, "voice")]) == [[120, -300]]
    with pytest.raises(ValueError, match="unmarked"):
        activity("silence_start: 1.5\nsilence_end: 5", 5, [])
    with pytest.raises(ValueError, match="missing"):
        activity("silence_start: 0\nsilence_end: 5", 5, [(1000, 2000, "voice")])
