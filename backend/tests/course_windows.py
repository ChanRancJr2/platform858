"""Prepare short, auditable in-memory voice windows and frames from pinned synthetic courses."""

import hashlib
import io
import json
import os
import subprocess
import wave
from pathlib import Path

from tests.course_sources import FF_HASH, ROOT, digest

COURSES = {
    "V-01": "246af1d3e350e47978542e19fda121929b96c23fe0e7767b97c315fee3dcb9ea",
    "V-02": "528a15ac07668c91551e30c633d48b099ebc70e01cec9ccfe7b212b1e367fabd",
}
# Half-open source spans in milliseconds, including original quiet handles on both sides.
SEGMENTS = {
    "first": ("V-01", [(2500000, 2506000), (2540000, 2546000)]),
    "reprise": ("V-01", [(5470000, 5476000)]),
    "second": ("V-02", [(481000, 487000), (511000, 517000)]),
}
FRAMES = {"condition": ("V-01", 2503000), "comparison": ("V-02", 522000)}
FOLDER = ROOT / ".local" / "review-windows-v1"


def sample(codec, source, ms, *args):
    return subprocess.run(
        [
            str(codec),
            "-v",
            "error",
            "-nostdin",
            "-threads",
            "1",
            "-ss",
            f"{ms / 1000:.3f}",
            "-i",
            str(source),
            "-map_metadata",
            "-1",
            "-threads",
            "1",
            *args,
            "pipe:1",
        ],
        check=True,
        capture_output=True,
        timeout=25,
    ).stdout


def voice(codec, source, spans):
    result = io.BytesIO()
    mapping = []
    offset = 0
    with wave.open(result, "wb") as dest:
        dest.setparams((1, 2, 16000, 0, "NONE", "NONE"))
        for a, b in spans:
            raw = sample(
                codec,
                source,
                a,
                "-t",
                f"{(b - a) / 1000:.3f}",
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-f",
                "s16le",
            )
            if len(raw) != (b - a) * 32 or max(raw) == 0:
                raise ValueError("incomplete voice window")
            dest.writeframes(raw)
            mapping.append({"sample": [offset, offset + b - a], "source": [a, b]})
            offset += b - a
    return result.getvalue(), mapping


def prepare():
    codec = Path(os.environ["APP858_FFMPEG"])
    if digest(codec) != FF_HASH:
        raise ValueError("codec")
    sources = {key: ROOT / ".local" / "p07-source" / (key + ".mp4") for key in COURSES}
    if not all(digest(v) == COURSES[k] for k, v in sources.items()):
        raise ValueError("original changed")
    samples = {}
    for name, (key, ms) in FRAMES.items():
        raw = sample(
            codec,
            sources[key],
            ms,
            "-an",
            "-frames:v",
            "1",
            "-vf",
            "scale=960:540",
            "-c:v",
            "png",
            "-f",
            "image2pipe",
        )
        samples[name + ".png"] = (raw, key, ms)
    for name, (key, spans) in SEGMENTS.items():
        raw, bounds = voice(codec, sources[key], spans)
        samples[name + ".wav"] = (raw, key, bounds)
    FOLDER.mkdir(exist_ok=False)
    report = {}
    for name, (raw, key, positions) in samples.items():
        with (FOLDER / name).open("xb") as f:
            f.write(raw)
        report[name] = {
            "course": key,
            "original": COURSES[key],
            "positions": positions,
            "bytes": len(raw),
            "hash": hashlib.sha256(raw).hexdigest(),
        }
    (FOLDER / "mapping.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    print({k: (v["bytes"], v["hash"]) for k, v in report.items()})


if __name__ == "__main__":
    prepare()
