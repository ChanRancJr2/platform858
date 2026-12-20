from dataclasses import replace
from itertools import combinations
from uuid import UUID
from xml.etree import ElementTree

import pytest

from app.evidence_checks import Control, Span, gaps
from app.grounded import Passage, answer
from app.media_review import (CHANNELS, Transcription, candidate, convolution, inspect,
                              parse_vtt, plateau, reconcile, review)
from app.platform_run import CASES
from app.retrieval import Document, Insufficient

OK = Control(4, 4, True)
STALE = Control(4, 6, True)
VTT = ("WEBVTT\n\n00:41:40.000 --> 00:41:55.000\n仅限等宽\n\n"
       "00:41:55.000 --> 00:42:20.000\n卷积呈三角形\n")


@pytest.mark.parametrize("track", ["voice", "subtitle", "board"])
def test_three_tracks(track):
    original = tuple(cue for lane in ("voice", "subtitle", "board")
                     for cue in parse_vtt("V01", lane, VTT))
    selected = tuple(c for c in original if c.span.track != track or c.text != "仅限等宽")
    assert not review(original, original, OK)
    assert review(original, selected, OK) == ((track, 2500000, 2515000, "missing"),)
    foreign = parse_vtt("V02", track, VTT)[0]
    assert len(review(original, selected+(foreign,), OK)) == 2
    assert review(original, original+(foreign,), OK)[0][-1] == "unverified"
    with pytest.raises(Insufficient):
        review(original, selected, STALE)


@pytest.mark.parametrize("raw", ["", VTT.replace("41:40", "60:40"), VTT.replace("仅", "<i>仅"),
                                 VTT.replace("00:41:55.000 -->", "00:41:54.999 -->")])
def test_malformed(raw):
    with pytest.raises(ValueError):
        parse_vtt("V01", "voice", raw)


def test_anchor():
    image = Transcription("KB01", 5, (30, 40, 320, 65), "x(t-4)")
    assert reconcile(image, image, OK)[0] == "matched"
    for other in [replace(image, formula="x(t+4)"), replace(image, version="KB02")]:
        assert reconcile(image, other, OK) == ("review", "KB01", 5, image.box)
    with pytest.raises(Insufficient):
        reconcile(image, image, STALE)
    assert gaps(Span("V01", "axis", 0, 5), (Span("V01", "axis", 0, 2),)) == ((2, 5),)


def test_rectangles():
    assert plateau(1, 3) == (1, 3) and plateau(3, 2) == (2, 3)
    assert plateau(2, 2) == (2, 2)
    for a in range(1, 10):
        for b in range(1, 10):
            points = convolution(a, b)
            assert points == convolution(b, a)
            assert sum(y for _, y in points) == a*b
    with pytest.raises(ValueError):
        convolution(0, 1)


def test_channels():
    items = [candidate(ch, OK) for ch in CHANNELS]
    for item in items:
        assert inspect(item, OK) == "human_review"
        assert ElementTree.fromstring(item.board).attrib["viewBox"] == "0 0 520 308"
        assert all(f">{n}</text>" in item.board for n in range(6))
        assert len(item.shots) == len(item.voice) == 4
        assert "宽分别为2和3" in item.copy and "[2,3]" in item.copy
        for broken in [replace(item, captions=item.captions.replace("[2,3]", "[1,3]")),
                       replace(item, voice=item.voice[1:]), replace(item, board=""),
                       replace(item, ref="X1"), replace(item, version="old")]:
            with pytest.raises(Insufficient):
                inspect(broken, OK)
        with pytest.raises(Insufficient):
            inspect(item, STALE)
    assert all(a.copy != b.copy for a, b in combinations(items, 2))


@pytest.mark.parametrize("case", CASES)
def test_answers(case):
    spec = CASES[case]
    corpus = tuple(Passage(Document(UUID(int=i), text, (1., 0.)), ref, "release", i, OK)
                   for i, (ref, text) in enumerate(spec.evidence, 1))
    result = answer(case, "release", (1., 0.), lambda: corpus)
    assert tuple(r[2] for r in result.citations) == spec.required
    assert {"K03": "[2,3]", "K04": "等宽", "K12": "无法支持"}[case] in result.text
    for missing in (corpus[1:], (replace(corpus[0], edition="other"), *corpus[1:]),
                    (replace(corpus[0], access=STALE), *corpus[1:])):
        with pytest.raises(Insufficient):
            answer(case, "release", (1., 0.), lambda: missing)
    reads = iter([corpus, corpus[1:]])
    with pytest.raises(Insufficient):
        answer(case, "release", (1., 0.), lambda: next(reads))


def test_replay_anchor():
    item = candidate("BILI", OK)
    cues = parse_vtt(item.version, "subtitle", item.captions)
    point, = [cue for cue in cues if "[2,3]" in cue.text]
    assert point.span.start % 1000 == 0
    assert f"回看第 {point.span.start // 1000} 秒" in cues[-1].text
    assert "平顶" in item.shots[2]
