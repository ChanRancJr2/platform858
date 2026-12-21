"""Decode and cut the two fixed synthetic courses. Only local, trusted lab output."""

import json
import re
import shutil
import sys
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path

from app.course import Chapter, chapters, related, remap, stamp, vtt
from app.evidence_checks import Control
from app.media_review import parse_vtt

from .course_sources import LESSONS, ROOT, Codec, boards, digest

# Editorial decisions in original seconds, deliberately independent of container keyframes.
CUTS = {
    "DY-B-r1": ("V-01", [(2515, 2519), (2531, 2536)], "漏了什么条件？", "退修   /   禁止交付"),
    "DY-B": (
        "V-01",
        [(2500, 2506), (2531, 2535), (2540, 2546), (2550, 2555)],
        "只改一个宽度，尖顶就消失了",
        "把宽度改成 2 和 5，平顶有多长？",
    ),
    "DY-A": (
        "V-02",
        [(480, 487), (510, 517), (520, 525)],
        "尖顶还是平顶？先选再看",
        "等宽才有尖顶。你猜对了吗？",
    ),
    "BL-A": (
        "V-02",
        [(480, 487), (495, 500), (510, 517), (520, 525), (530, 535)],
        "暂停跟练   /   算出下一次重叠",
        "回看 07、12、19 秒，核对你的计算。",
    ),
    "BL-B": (
        "V-01",
        [(2500, 2506), (2515, 2520), (2523, 2528), (2531, 2536), (2540, 2546), (2550, 2555), (2560, 2565)],
        "一张图看懂翻转、平移、求交",
        "回到第 11 秒，用交集长度检验积分。",
    ),
}


def inspect(codec, source, dest):
    meta = json.loads(source.with_suffix(".json").read_text("utf8"))
    name = source.stem
    duration, shots, _ = LESSONS[name]
    if digest(source) != meta["digest"] or duration != meta["duration"]:
        raise ValueError("changed source")
    log = codec.run(
        "-i",
        source,
        "-map",
        "0:a:0",
        "-c",
        "copy",
        name + ".m4a",
        "-map",
        "0:v:0",
        "-c",
        "copy",
        name + "-picture.mp4",
        "-map",
        "0:v:0",
        "-vf",
        "scdet=t=0.5",
        "-f",
        "null",
        "-",
    )
    for value in (
        "Duration: " + stamp(duration * 1000)[:-1],
        "960x540",
        "24000 Hz, mono",
        "1 fps",
        "16384 tbn",
    ):
        if value not in log:
            raise ValueError("stream mismatch " + value)
    detected = [int(t) for t in re.findall(r"lavfi.scd.time: (\d+)\s", log)]
    (dest / (name + ".log")).write_text(log, encoding="utf8")
    board = boards()
    spans = []
    for (at, key), (end, _) in zip(shots, shots[1:] + [(duration, None)]):
        codec.run("-ss", at, "-i", source, "-frames:v", 1, "-update", 1, f"{name}-{at}.png")
        if key not in ("intro", "practice", "blocked"):
            spans.append((at * 1000, end * 1000, "矩形卷积", (board[key]["a"], board[key]["b"])))
    group = chapters(meta["digest"], spans, Control(1, 1, True))
    (dest / (name + ".vtt")).write_text(vtt(meta["voice"]), encoding="utf8")
    expected = [t for t, _ in shots[1:]]
    print(name, "detected", detected, "expected", expected, flush=True)
    stats = dict(
        source=meta["digest"],
        duration=duration,
        detected=detected,
        expected=expected,
        missed=sorted(set(expected) - set(detected)),
        extra=sorted(set(detected) - set(expected)),
        chapters=[dict(asdict(c), highlight=c.highlight) for c in group],
    )
    return stats, group


def prepare(codec, source, start, end):
    # An independently identified whole-file derivative. Raw footage is never a delivery input.
    dest = source.stem + "-clean.mp4"
    codec.run(
        "-ss",
        start,
        "-i",
        source,
        "-t",
        end - start,
        "-map",
        "0:v",
        "-map",
        "0:a",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        15,
        "-threads",
        2,
        "-c:a",
        "aac",
        dest,
    )
    return dict(digest=digest(codec.folder / dest), origin=start, end=end, release=dest)


def export(codec, title, clean, voice, shots):
    source, edits, heading, prompt = CUTS[title]
    folder = codec.folder
    if digest(folder / clean["release"]) != clean["digest"]:
        raise ValueError("changed release")
    vertical = title.startswith("DY")
    w, h = (720, 1280) if vertical else (1280, 720)
    y = 381 if vertical else 74
    width = 720 if vertical else 880
    inputs, graph, parts, storyboard = [], [], [], []
    duration = 0
    for i, (a, b) in enumerate(edits):
        if not clean["origin"] <= a < b <= clean["end"]:
            raise ValueError("outside clean version")
        inputs += ["-ss", a - clean["origin"], "-t", b - a, "-threads", 1, "-i", clean["release"]]
        graph += [f"[{i}:v]fps=12,setpts=PTS-STARTPTS[v{i}]", f"[{i}:a]asetpts=PTS-STARTPTS[a{i}]"]
        parts.append(f"[v{i}][a{i}]")
        key = max((t, k) for t, k in shots if t <= a)[1]
        storyboard.append(
            dict(start=duration, end=duration + b - a, shot=key, line=boards()[key]["title"], source=[a, b])
        )
        duration += b - a
    cues = remap(voice, source, [(a * 1000, b * 1000) for a, b in edits])
    (folder / (title + ".vtt")).write_text(vtt(cues), encoding="utf8")

    # Use plain fixed files so editorial punctuation never becomes a filter expression.
    def draw(key, line, size, pos, color="white", when=None):
        filename = title + "-" + key + ".txt"
        (folder / filename).write_text(line, encoding="utf8")
        rule = f"drawtext=font='Microsoft YaHei':textfile={filename}:expansion=none:fontsize={size}:fontcolor={color}:x=(w-tw)/2:y={pos}"
        return rule + (f":enable='{when}'" if when else "")

    quiz = title == "DY-A"
    pause = title == "BL-A"
    header = "*".join(f"(lt(t,{t - 2})+gte(t,{t}))" for t in (7, 12, 19)) if pause else None
    layers = [
        f"scale={width}:-2",
        f"pad={w}:{h}:(ow-iw)/2:{y}:color=0x071928",
        draw("heading", heading, 38, 182 if vertical else 22, when=header),
        draw("prompt", prompt, 27, 1100 if vertical else 666, "0x67E6C3", "gte(t,2)" if quiz else None),
    ]
    if vertical:
        layers += [draw("label", "858    /    信号与系统     ·     合成演示", 24, 95, "0x83B5C5")]
        for i, shot in enumerate(storyboard):
            layers += [
                draw(
                    str(i),
                    f"0{i + 1}   /   " + shot["line"],
                    28,
                    846,
                    "0xFFCA83",
                    f"gte(t,{max(2 if quiz else 0, shot['start'])})*lt(t,{shot['end']})",
                )
            ]
    if quiz:
        # Hide the solution in the slide, numbered caption and call to action until the reveal.
        layers += [
            "drawbox=x=0:y=360:w=720:h=440:c=0x071928:t=fill:enable='lt(t,2)'",
            "drawbox=x=148:y=495:w=424:h=54:c=0x67E6C3:t=fill:enable='lt(t,2)'",
            "drawbox=x=148:y=585:w=424:h=54:c=0xFFCA83:t=fill:enable='lt(t,2)'",
            draw("quiz", "宽 2 和 2  /  你会怎么画？", 34, 680, "white", "lt(t,2)"),
        ]
    if title == "DY-B-r1":
        layers += ["drawbox=x=22:y=508:w=273:h=55:c=0x10283e:t=fill"]
    if pause:
        for i, (t, question) in enumerate(
            [(7, "①   向右一格，还剩多长？"), (12, "②   改成宽 1、3 呢？"), (19, "③   移到中间呢？")]
        ):
            layers += [
                draw(str(i), "暂停   " + question, 32, 22, "0xFFCA83", f"gte(t,{t - 2})*lt(t,{t})")
            ]
    if cues:
        parse_vtt(title, "subtitle", vtt(cues))
        layers += [
            f"subtitles={title}.vtt:force_style='Fontname=Microsoft YaHei,Fontsize={10 if vertical else 13},MarginV={63 if vertical else 32},Outline=1'"
        ]
    graph += [
        "".join(parts) + f"concat=n={len(parts)}:v=1:a=1[lesson][sound]",
        "[lesson]" + ",".join(layers) + "[cut]",
    ]
    codec.run(
        *inputs,
        "-filter_complex",
        ";".join(graph),
        "-map",
        "[cut]",
        "-map",
        "[sound]",
        "-t",
        duration,
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-preset",
        "veryfast",
        "-threads",
        2,
        "-crf",
        17,
        "-c:a",
        "aac",
        "-movflags",
        "+faststart",
        title + ".mp4",
    )
    log = codec.run("-i", title + ".mp4", "-af", "volumedetect", "-f", "null", "-")
    if f"{w}x{h}" not in log or "Duration: " + stamp(duration * 1000)[:-1] not in log:
        raise ValueError(log[-1200:])
    volume = float(re.search(r"max_volume: ([-.0-9]+)", log).group(1))
    if cues and volume < -35:
        raise ValueError("missing sound")
    for pos in sorted({0, 3, *(s["start"] for s in storyboard)}):
        codec.run("-ss", pos, "-i", title + ".mp4", "-frames:v", 1, "-update", 1, f"{title}-{pos}.png")
    return dict(
        source=source,
        edition=clean["digest"],
        shots=storyboard,
        voice=cues,
        heading=heading,
        action=prompt,
        duration=duration,
        width=w,
        height=h,
        peak=volume,
        digest=digest(folder / (title + ".mp4")),
    )


def recipe(name, source):
    parts = [
        digest(source),
        digest(source.with_suffix(".json")),
        digest(Path(__file__)),
        digest(Path(__file__).with_name("course_sources.py")),
        digest(ROOT / "backend/app/course.py"),
        digest(ROOT / "backend/app/media_review.py"),
        name,
    ]
    return sha256("|".join(parts).encode()).hexdigest()


def inventory(name):
    """Exact local outputs for the fixed source, including silent counterexample assets."""
    files = {name + end for end in ("-clean.mp4", "-picture.mp4", ".m4a", ".vtt", ".log")}
    files.update(f"{name}-{second}.png" for second, _ in LESSONS[name][1])
    for title, (course, edits, _, _) in CUTS.items():
        if course != name:
            continue
        files.update(title + ext for ext in (".mp4", ".vtt", "-heading.txt", "-prompt.txt"))
        times = {3}
        t = 0
        for a, b in edits:
            times.add(t)
            t += b - a
        files.update(f"{title}-{point}.png" for point in times)
        if title.startswith("DY"):
            files.add(title + "-label.txt")
            files.update(f"{title}-{i}.txt" for i in range(len(edits)))
        if title == "DY-A":
            files.add(title + "-quiz.txt")
        if title == "BL-A":
            files.update(f"{title}-{i}.txt" for i in range(3))
    return files


def _summary_digest(data):
    # Accidental corruption detection only. Never trust an externally supplied checkpoint.
    return sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def checkpoint(folder, name, source, report):
    cuts = {k: v for k, v in report["cuts"].items() if v["source"] == name}
    outputs = {
        p.name: digest(p) for p in folder.iterdir() if p.is_file() and p.name.startswith((name, *cuts))
    }
    if set(outputs) != inventory(name):
        raise ValueError("incomplete or mixed checkpoint")
    data = dict(recipe=recipe(name, source), outputs=outputs, cuts=cuts, stats=report["assets"][name])
    data["checksum"] = _summary_digest(data)
    with (folder / (name + "-complete.json")).open("x", encoding="utf8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def restore(folder, prior, name, source, report):
    # Explicit reuse of a completed, local synthetic fixture only. No mutable business artifacts.
    manifest = prior / (name + "-complete.json")
    if prior.is_symlink() or prior.is_junction() or manifest.is_symlink():
        raise ValueError("unexpected checkpoint path")
    data = json.loads(manifest.read_text("utf8"))
    if data.pop("checksum", None) != _summary_digest(data):
        raise ValueError("changed checkpoint metadata")
    if recipe(name, source) != data["recipe"] or set(data["cuts"]) != {
        k for k, v in CUTS.items() if v[0] == name
    }:
        raise ValueError("input or recipe changed")
    outputs = data["outputs"]
    if set(outputs) != inventory(name):
        raise ValueError("incomplete or mixed checkpoint")
    for key, cut in data["cuts"].items():
        if cut["source"] != name or cut["duration"] != sum(b - a for a, b in CUTS[key][1]):
            raise ValueError("changed storyboard")
    for file, expected in outputs.items():
        if not re.fullmatch(r"[A-Za-z0-9-]+[.](mp4|m4a|log|png|txt|vtt)", file):
            raise ValueError("unexpected output")
        original = prior / file
        if original.is_symlink() or not original.is_file() or digest(original) != expected:
            raise ValueError("changed checkpoint")
    for file, expected in outputs.items():
        original = prior / file
        with original.open("rb") as src, (folder / file).open("xb") as dst:
            shutil.copyfileobj(src, dst)
        if digest(folder / file) != expected:
            raise ValueError("copy error")
    stats = data["stats"]
    report["assets"][name] = stats
    report["cuts"].update(data["cuts"])
    print("verified and reused", name, len(outputs), flush=True)
    return [
        Chapter(r["source"], r["topic"], tuple(r["widths"]), r["start"], r["end"], tuple(r["cuts"]))
        for r in stats["chapters"]
    ]


def main(exe, batch, run, reuse_v01=None):
    if not all(re.fullmatch("p07-[a-z0-9-]+", s) for s in (batch, run)):
        raise ValueError("expected p07-*")
    if reuse_v01 is not None and not re.fullmatch("p07-[a-z0-9-]+", reuse_v01):
        raise ValueError("invalid prior run")
    folder = ROOT / ".local" / run
    folder.mkdir(exist_ok=False)
    codec = Codec(exe, folder)
    report = {"group": "COURSE-858 v1 / 2026-12-20 / annotated synthetic", "assets": {}, "cuts": {}}
    groups = []
    for name, limits in [("V-01", (2500, 2570)), ("V-02", (480, 540))]:
        source = ROOT / ".local" / batch / (name + ".mp4")
        if name == "V-01" and reuse_v01:
            groups.extend(restore(folder, ROOT / ".local" / reuse_v01, name, source, report))
            checkpoint(folder, name, source, report)
            continue
        stats, group = inspect(codec, source, folder)
        groups.extend(group)
        stats["clean"] = prepare(codec, source, *limits)
        report["assets"][name] = stats
        voice = parse_vtt(name, "voice", (folder / (name + ".vtt")).read_text("utf8"))
        for title, (ref, *_) in CUTS.items():
            if ref == name:
                item = export(codec, title, stats["clean"], voice, LESSONS[name][1])
                report["cuts"][title] = item
                print(title, item["duration"], item["peak"], flush=True)
        checkpoint(folder, name, source, report)
    report["matches"] = [(a.source, a.start, b.source, b.start, mode) for a, b, mode in related(groups)]
    (folder / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")


if __name__ == "__main__":
    main(*sys.argv[1:])
