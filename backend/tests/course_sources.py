"""COURSE-858 v1, synthetic fixture, 2026-12-20. No model calls or network."""

import json
import re
import subprocess
import sys
import wave
from hashlib import file_digest
from pathlib import Path

from app.media_review import convolution

ROOT = Path(__file__).resolve().parents[2]
FF_HASH = "3256173f3f8bffd7df12227c68adf68025edb1832273a9530688a7bb1ed8edec"
SOUNDS = (
    (
        "c625d579bd42b2fc2d0b0c2b7feb0b90ae10b59143afd5c753e2f3f64f461786",
        "这两个矩形必须等宽，结果才是三角形。",
    ),
    (
        "68c32c1d16f33fc020d2deb7c98812f2139be068db6bb1aa4a504280f7f0b941",
        "这幅图仅作示意，请保留完整的横轴。",
    ),
)
# Absolute whole seconds on a 1 fps slide timeline. Unused intervals hold a practice frame.
LESSONS = {
    "V-01": (
        7200,
        [
            (0, "intro"),
            (2500, "condition"),
            (2515, "board"),
            (2523, "move"),
            (2531, "peak"),
            (2540, "change"),
            (2550, "flat"),
            (2560, "exit"),
            (2570, "blocked"),
            (2580, "intro"),
            (5470, "peak"),
            (5480, "extra"),
            (5495, "intro"),
        ],
        [(2501, 0), (2541, 1), (5471, 0)],
    ),
    "V-02": (
        2700,
        [
            (0, "practice"),
            (480, "again"),
            (495, "replay"),
            (510, "new"),
            (520, "slide"),
            (530, "leave"),
            (540, "practice"),
        ],
        [(482, 0), (512, 1)],
    ),
}


def boards():
    out = {}

    def add(key, label, title, note, a=2, b=2, dark=False, step=None):
        out[key] = dict(
            label=label, title=title, note=note, a=a, b=b, points=convolution(a, b), dark=dark, step=step
        )

    add(
        "intro",
        "V-01   直播回放  ·  自习",
        "两个矩形相遇时，重叠有多长？",
        "合成课件   /   暂停练习，依次代入 0、1、2、3、4。",
    )
    add(
        "condition",
        "V-01   课件   01",
        "先核条件，两块矩形都宽 2",
        "两块等宽。只有完全对齐的那一刻，重叠长度才达到 2。",
    )
    add(
        "board",
        "V-01   板书   02",
        "第一步，翻转第二块矩形",
        "把时间方向反过来。移动后，第二块占据 [t − b, t]。",
        dark=True,
        step=0,
    )
    add(
        "move",
        "V-01   板书   03",
        "第二步，向右平移一格",
        "区间交集为 [0, 1]。高度都是 1，积分就是重叠长度。",
        dark=True,
        step=1,
    )
    add(
        "peak",
        "V-01   板书   04",
        "第三步，求交集",
        "所以这里是三角形。再往右移，重叠长度马上变小。",
        dark=True,
    )
    add(
        "change",
        "V-01   变式   05",
        "只改一个宽度，尖顶就消失了",
        "把第二块从 2 加宽到 3。短块刚好全部进入。",
        2,
        3,
    )
    add(
        "flat",
        "V-01   变式   06",
        "再推一格，短块仍在长块里",
        "从 t = 2 到 t = 3，重叠保持为 2，平顶长 1。",
        2,
        3,
        True,
        3,
    )
    add(
        "exit",
        "V-01   自测   07",
        "移到第 4 格，为什么开始下降？",
        "重叠只剩 1。回看两块边界，试画宽 2 和 5 的结果。",
        2,
        3,
        False,
        4,
    )
    add(
        "blocked",
        "V-01   禁用浮层",
        "模拟学员插话，整版仅限加工",
        "此段未获宣传许可。请返回资料管理员重新核查。",
        dark=True,
    )
    add("extra", "V-01   复习", "把第二个宽度换成 5", "最长重叠仍为 2，平顶长度变为 3。", 2, 5)
    add(
        "practice",
        "V-02   课堂录播   /   自习",
        "画图训练，先找最长的重叠",
        "合成课件   /   先算拐点，再标出端点。",
        1,
        3,
        True,
    )
    add("again", "V-02   课堂   01", "复习，等宽时峰顶只有一个点", "两块宽度均为 2，只有 t = 2 时完全重合。")
    add(
        "replay", "V-02   课堂   02", "超过峰值后会怎样？", "两块错开一格，卷积值从 2 降到 1。", 2, 2, True, 3
    )
    add("new", "V-02   课堂   03", "换一组宽度，1 和 3", "短块刚刚进去，最长重叠为 1。", 1, 3)
    add("slide", "V-02   课堂   04", "短块可以在里面移动两格", "从 1 到 3，重叠长度都为 1。", 1, 3, True, 2)
    add(
        "leave",
        "V-02   课堂   05",
        "最后重叠归零",
        "t = 4 时两块只有端点相接，交集长度为 0。",
        1,
        3,
        False,
        4,
    )
    return out


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


class Codec:
    def __init__(self, exe, folder):
        self.exe, self.folder = Path(exe).resolve(strict=True), folder
        if digest(self.exe) != FF_HASH:
            raise ValueError("review this FFmpeg build before use")

    def run(self, *args, timeout=240):
        result = subprocess.run(
            [
                self.exe,
                "-hide_banner",
                "-nostdin",
                "-n",
                "-xerror",
                "-nostats",
                "-filter_threads",
                "1",
                "-filter_complex_threads",
                "1",
                "-threads",
                "1",
                *map(str, args),
            ],
            cwd=self.folder,
            capture_output=True,
            timeout=timeout,
        )
        log = result.stderr.decode("utf8", "replace")
        if result.returncode:
            raise RuntimeError(log[-1300:])
        return log


def generate(codec, name, duration, shots, voices):
    folder = codec.folder
    concat = []
    for (t, key), (end, _) in zip(shots, shots[1:] + [(duration, None)]):
        concat += [f"file '{key}.png'", "option framerate 1", f"duration {end - t}"]
    concat += [f"file '{shots[-1][1]}.png'", "option framerate 1"]
    (folder / "slides.txt").write_text("\n".join(concat), encoding="ascii")
    # Insert fixed, previously synthesized lines, keep silent practice intervals sparse.
    inputs, filters, cues = [], [], []
    for i, (t, index) in enumerate(voices, 1):
        wav = ROOT / f".local/p0611/tts-{index}.wav"
        expected, line = SOUNDS[index]
        if digest(wav) != expected:
            raise ValueError("audio changed")
        with wave.open(str(wav)) as src:
            ms = 1000 * src.getnframes() // src.getframerate()
        cues.append([t * 1000, t * 1000 + ms, line])
        inputs += ["-i", wav]
        filters.append(f"[{i}:a]adelay={t * 1000}:all=1[a{i}]")
    mix = "".join(f"[a{i + 1}]" for i in range(len(voices)))
    filters.append(f"{mix}amix=inputs={len(voices)}:normalize=0,apad[out]")
    codec.run(
        "-f",
        "concat",
        "-safe",
        0,
        "-i",
        "slides.txt",
        *inputs,
        "-filter_complex",
        ";".join(filters),
        "-map",
        "0:v",
        "-map",
        "[out]",
        "-t",
        duration,
        "-vf",
        "fps=1,format=yuv420p",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-g",
        12,
        "-threads",
        2,
        "-crf",
        16,
        "-c:a",
        "aac",
        "-b:a",
        "64k",
        "-movflags",
        "+faststart",
        name + ".mp4",
    )
    return cues


def main(exe, run):
    folder = ROOT / ".local" / run
    if not re.fullmatch("p07-[a-z0-9-]+", run):
        raise ValueError("expected new p07-* run")
    folder.mkdir(exist_ok=False, parents=True)
    codec = Codec(exe, folder)
    (folder / "boards.json").write_text(json.dumps(boards(), ensure_ascii=False), encoding="utf8")
    subprocess.run(["node", ROOT / "web/tests/course-plates.mjs", folder], check=True, timeout=60)
    for name, args in LESSONS.items():
        cues = generate(codec, name, *args)
        source = folder / (name + ".mp4")
        data = dict(digest=digest(source), duration=args[0], shots=args[1], voice=cues)
        (folder / (name + ".json")).write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")
        print(name, source.stat().st_size, data["digest"], flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:])
