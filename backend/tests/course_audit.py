"""Offline two-course media diagnostics. No inference, network or processing of uploads."""

import json
import math
import re
import subprocess
import sys
from array import array
from time import perf_counter

from app.course import remap, vtt
from app.media_review import parse_vtt
from tests.course_lab import CUTS, inventory
from tests.course_sources import LESSONS, ROOT, SOUNDS, Codec, digest
from tests.course_windows import COURSES


def require(value, reason):
    if not value:
        raise ValueError(reason)


def align(original, rendered, maximum=12):
    """Match short 20 ms RMS envelopes. This cannot check words or speaker identity."""
    def similarity(shift):
        a, b = original[max(0, -shift):], rendered[max(0, shift):]
        n = min(len(a), len(b))
        a, b = a[:n], b[:n]
        scale = math.sqrt(sum(x*x for x in a) * sum(y*y for y in b))
        return sum(x*y for x, y in zip(a, b, strict=True)) / scale if scale else 0

    if not any(original) or not any(rendered):
        raise ValueError("no speech")
    shifts = sorted(range(-maximum, maximum + 1), key=abs)
    winner = max(shifts, key=similarity)
    return 20 * winner, round(similarity(winner), 5)


def activity(log, duration, cues):
    """Offsets in ms relative to marked dialogue, excluding internal pauses."""
    voiced = []
    start = 0
    for what, value in re.findall(r"silence_(start|end): ([-.0-9]+)", log):
        at = round(float(value) * 1000)
        if what == "start" and at > start:
            voiced.append((start, at))
        if what == "end":
            start = at
    if duration * 1000 - start > 30:
        voiced.append((start, duration * 1000))
    windows = [[] for _ in cues]
    for a, b in voiced:
        overlaps = [i for i, (left, right, _) in enumerate(cues) if left < b and right > a]
        require(len(overlaps) == 1, "unmarked speech or merged windows")
        windows[overlaps[0]].append((a, b))
    require(all(windows), "missing speech")
    return [[w[0][0] - left, w[-1][1] - right] for w, (left, right, _) in zip(windows, cues, strict=True)]


def decode(codec, path, *args, start=None):
    require(path.is_file() and not path.is_symlink(), "missing file or link")
    options = ["-ss", str(start)] if start is not None else []
    proc = subprocess.run(
        [codec.exe, "-hide_banner", "-nostdin", "-nostats", "-xerror", "-threads", "1",
         "-filter_threads", "1", *options, "-protocol_whitelist", "file", "-i", path,
         "-threads", "1", *args, "pipe:1"],
        capture_output=True, timeout=180, check=True,
    )
    return proc.stdout, proc.stderr.decode("utf8", "replace")


def envelope(codec, path, a, b):
    pcm, _ = decode(codec, path, "-map", "0:a:0", "-t", str((b-a)/1000), "-ac", "1",
                    "-ar", "4000", "-f", "s16le", start=a/1000)
    values = array("h", pcm)
    if sys.byteorder != "little":
        values.byteswap()
    require(abs(len(values) - 4*(b-a)) <= 80, "unexpected speech length")
    return [math.sqrt(sum(x*x for x in values[i:i+80])/80) for i in range(0, len(values)-79, 80)]


def track(codec, path, video):
    flags = (["-map", "0:v:0", "-vf", "showinfo=checksum=0", "-pix_fmt", "yuv420p", "-c:v", "rawvideo"]
             if video else ["-map", "0:a:0", "-af", "silencedetect=n=-40dB:d=0.15", "-c:a", "pcm_s16le"])
    value, log = decode(codec, path, *flags, "-f", "hash", "-hash", "sha256")
    require(re.fullmatch(rb"SHA256=[0-9a-f]{64}", value.strip()), "invalid track hash")
    return value.decode("ascii").strip()[7:], log


def inspect_source(codec, folder, original, name):
    mp4 = original / (name+".mp4")
    data = json.loads(mp4.with_suffix(".json").read_text("utf8"))
    duration, shots, voiced = LESSONS[name]
    require(data["digest"] == digest(mp4) == COURSES[name], "raw source changed")
    require(data["duration"] == duration and data["shots"] == [list(s) for s in shots], "source timeline")
    voice = [(t*1000, t*1000 + (3840, 4080)[i], SOUNDS[i][1]) for t, i in voiced]
    require(data["voice"] == [list(cue) for cue in voice], "voice marks")
    require((folder/(name+".vtt")).read_text("utf8") == vtt(voice), "source subtitle mismatch")
    manifest = json.loads((folder/(name+"-complete.json")).read_text("utf8"))
    require(set(manifest["outputs"]) == inventory(name), "source file list")
    for file, expected in manifest["outputs"].items():
        path = folder/file
        require(not path.is_symlink() and digest(path) == expected, "source file digest")
    sound, log = track(codec, mp4, False)
    require(track(codec, folder/(name+".m4a"), False)[0] == sound, "demuxed sound differs")
    offsets = activity(log, duration, voice)
    picture, log = track(codec, mp4, True)
    require(track(codec, folder/(name+"-picture.mp4"), True)[0] == picture, "demuxed picture differs")
    frames = re.findall(r"\bn:\s*\d+.*?pts_time:\s*([.\d]+).*?iskey:\s*([01])", log)
    require([float(t) for t, _ in frames] == list(range(duration)), "picture timeline")
    keys = [int(float(t)) for t, flag in frames if flag == "1"]
    require(keys and keys[0] == 0, "missing initial keyframe")
    distances = [t - max(k for k in keys if k <= t) for t, _ in shots]
    require(max(distances) < 12, "excessive seek distance")
    return {"frames":len(frames), "keys":len(keys), "to_previous_key_s":distances, "voice_ms":offsets,
            "audio_sha256":sound, "video_sha256":picture, "outputs":len(manifest["outputs"])}


def inspect_cut(codec, folder, original, key, cut):
    name, ranges, heading, action = CUTS[key]
    duration = sum(b-a for a,b in ranges)
    path = folder/(key+".mp4")
    require(cut["digest"] == digest(path) and cut["source"] == name, "cut digest or source")
    require(cut["duration"] == duration and cut["heading"] == heading and cut["action"] == action, "cut intent")
    require([row["source"] for row in cut["shots"]] == [list(p) for p in ranges], "shot mismatch")
    markers = parse_vtt(name, "voice", (folder/(name+".vtt")).read_text("utf8"))
    cues = remap(markers, name, [(a*1000,b*1000) for a,b in ranges])
    require([list(c) for c in cues] == cut["voice"] and (folder/(key+".vtt")).read_text("utf8") == vtt(cues),
            "cut subtitle mismatch")
    sound, log = track(codec, path, False)
    offsets = activity(log, duration, cues)
    picture, log = track(codec, path, True)
    frames = len(re.findall(r"\bn:\s*\d+.*?pts_time:", log))
    require(frames == duration*12, "rendered frame count")
    aligned = []
    for a,b,line in cues:
        shot = next(s for s in cut["shots"] if s["start"]*1000 <= a < b <= s["end"]*1000)
        delta = (shot["source"][0]-shot["start"])*1000
        require(any(m.text == line and (m.span.start, m.span.end) == (a+delta,b+delta) for m in markers),
                "unmatched source dialogue")
        reference = envelope(codec, original/(name+".mp4"), a+delta, b+delta)
        delay, score = align(reference, envelope(codec, path, a, b))
        require(abs(delay) <= 120 and score >= 0.90, f"{key}: inspect alignment {delay} ms, {score}")
        aligned.append([delay, score])
    return {"frames":frames, "seconds":duration, "voice_ms":offsets, "aligned":aligned,
            "audio_sha256":sound, "video_sha256":picture}


def framing(codec, folder):
    """Compare fixed lesson regions in decoded frames, including inside each timed overlay."""
    def sample(title, second, crop):
        raw, _ = decode(codec, folder/(title+".mp4"), "-frames:v", "1", "-vf", "crop="+crop,
                        "-pix_fmt", "gray", "-f", "rawvideo", start=second)
        require(raw, "missing frame")
        return raw

    quiz = ["660:36:30:392", "660:60:30:720", "660:90:30:810", "660:90:30:1070"]
    light = []
    for at in (0, 1.75, 3):
        light.append([sum(v > 90 for v in sample("DY-A", at, region)) for region in quiz])
    overlap = []
    for t in (7, 12, 19):
        # While the header changes, retain the same full board between successive shots.
        before, during = [sample("BL-A", at, "660:110:310:280") for at in (t-2.25, t-1)]
        delta = sum(abs(a-b) for a,b in zip(before,during,strict=True)) / len(before)
        overlap.append(round(delta, 3))
    print("framing", json.dumps({"bright_pixels": light, "board_mae": overlap}), flush=True)
    require(max(light[0]+light[1]) < 15 and min(light[2]) > 100, "answer visible early or never revealed")
    require(max(overlap) < 3, "practice overlay covers board")


def audit(exe, source, run):
    require(all(re.fullmatch("p07-[a-z0-9-]+", value) for value in (source, run)), "expected local fixture")
    original, folder = (ROOT/".local"/path for path in (source, run))
    require(all(not p.is_symlink() and not p.is_junction() for p in (original,folder)), "linked fixture")
    codec = Codec(exe, folder)
    report = json.loads((folder/"report.json").read_text("utf8"))
    require(set(report["cuts"]) == set(CUTS) and set(report["assets"]) == set(LESSONS), "incomplete report")
    framing(codec, folder)
    start = perf_counter()
    for name in LESSONS:
        print(name, json.dumps(inspect_source(codec, folder, original, name)), flush=True)
    for key in CUTS:
        print(key, json.dumps(inspect_cut(codec, folder, original, key, report["cuts"][key])), flush=True)
    print("decoded and checked", round(perf_counter()-start, 3), "s")


if __name__ == "__main__":
    audit(*sys.argv[1:])
