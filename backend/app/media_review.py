"""Review annotated source tracks in original time. No OCR, ASR or publication."""
from dataclasses import dataclass
from html import escape
import re

from .evidence_checks import Control, Span, gaps
from .retrieval import Insufficient


@dataclass(frozen=True)
class Cue:
    span: Span
    text: str


def millis(stamp):
    match = re.fullmatch(r"(\d\d):([0-5]\d):([0-5]\d)\.(\d{3})", stamp, re.ASCII)
    if not match:
        raise ValueError("timestamp")
    h, m, s, ms = map(int, match.groups())
    return ((h * 60 + m) * 60 + s) * 1000 + ms


def parse_vtt(version, track, raw):
    """Restricted WebVTT subset. No markup, overlapping lines, styles or offsets."""
    if len(raw) > 256_000 or track not in {"voice", "subtitle", "board"}:
        raise ValueError("track")
    head, *blocks = raw.removeprefix("\ufeff").replace("\r\n", "\n").rstrip("\n").split("\n\n")
    if head != "WEBVTT" or not blocks:
        raise ValueError("header")
    result = []
    for block in blocks:
        times, body = block.split("\n")
        start, end = map(millis, times.split(" --> "))
        if (not body.strip() or not body.isprintable() or "<" in body or ">" in body
                or result and start < result[-1].span.end):
            raise ValueError("ambiguous cue")
        result.append(Cue(Span(version, track, start, end), body))
    return tuple(result)


def review(original, selected, control):
    """Check the complete approved reference, including extra conflicting statements."""
    if not control.permits() or not original:
        raise Insufficient
    issues = []
    for item in original:
        spans = tuple(c.span for c in selected if c.text == item.text)
        for left, right in gaps(item.span, spans):
            issues.append((item.span.track, left, right, "missing"))
    for item in selected:
        spans = tuple(c.span for c in original if c.text == item.text)
        for left, right in gaps(item.span, spans):
            issues.append((item.span.track, left, right, "unverified"))
    return tuple(issues)


@dataclass(frozen=True)
class Transcription:
    version: str
    page: int
    box: tuple[int, int, int, int]
    formula: str


def reconcile(image, text, control):
    if not control.permits():
        raise Insufficient
    x, y, w, h = image.box
    if not image.version or image.page < 1 or min(x, y) < 0 or min(w, h) <= 0 or not image.formula:
        raise ValueError("anchor")
    if image != text:
        return ("review", image.version, image.page, image.box)
    return ("matched", image.version, image.page, image.box)


def convolution(a, b):
    """Unit-height pulses starting at 0. Compute overlap, retaining both plateau endpoints."""
    if any(type(n) is not int or not 1 <= n <= 100 for n in (a, b)):
        raise ValueError("width")
    return tuple((t, max(0, min(a, t) - max(0, t-b))) for t in range(a+b+1))


def plateau(a, b):
    points = convolution(a, b)
    top = [x for x, y in points if y == min(a, b)]
    return top[0], top[-1]


CHANNELS = {
    "XHS": ("小红书", "读图笔记", "先标出两个宽度", "收藏图卡，换一组宽度再画一次。"),
    "DY": ("抖音", "竖屏口播", "为什么顶端有一段是平的？", "暂停看横轴，平顶从哪一刻开始？"),
    "WX": ("微信公众号", "图解推导", "把卷积值看作重叠长度", "回复你的推导，说明短矩形何时完全进入。"),
    "ZH": ("知乎", "问题拆解", "矩形卷积一定是三角形吗？", "试把两个宽度都改成 2，比较峰顶。"),
    "BILI": ("哔哩哔哩", "板书分镜", "看懂平顶的起点和终点", "回看第 12 秒，找出平顶的两个端点。"),
}


@dataclass(frozen=True)
class Candidate:
    channel: str
    version: str
    ref: str
    copy: str
    board: str
    voice: tuple[str, ...]
    captions: str
    shots: tuple[str, ...]


def candidate(channel, control):
    """Independent fixed KB01 synthetic release. Does not reuse revoked gateway rows."""
    if not control.permits() or channel not in CHANNELS:
        raise Insufficient
    label, kind, intro, close = CHANNELS[channel]
    left, right = plateau(2, 3)
    points = convolution(2, 3)
    fact = f"两矩形从零起，高均为1，宽分别为2和3。短矩形完全重叠时，卷积平顶为[{left},{right}]。"
    voice = (intro, fact.split("。")[0]+"。", fact.split("。")[1]+"。", close)
    shots = {
        "XHS": ("打开笔记卡", "分色标出宽度", "圈出平顶区间", "展示自测问题"),
        "DY": ("提问卡", "完整显示坐标", "高亮两个端点", "暂停思考"),
        "WX": ("写出重叠长度", "图注标明条件", "标出平顶范围", "引导回复"),
        "ZH": ("展示待解问题", "列出反例条件", "用平顶反驳", "留下等宽变式"),
        "BILI": ("标明观察任务", "板书两组宽度", "高亮平顶端点", "回看平顶分镜"),
    }[channel]
    captions = "WEBVTT\n\n" + "\n\n".join(
        f"00:00:{i*6:02}.000 --> 00:00:{(i+1)*6:02}.000\n{line}" for i, line in enumerate(voice)) + "\n"
    curve = " ".join(f"{50+x*84},{242-y*66}" for x, y in points)
    ticks = "".join(f'<text x="{50+x*84}" y="266">{x}</text>' for x, _ in points)
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 520 308" role="img" '
           f'aria-label="{escape(intro)}，平顶区间为二到三">'
           '<rect width="520" height="308" rx="16" fill="#112e3a"/>'
           '<g font-family="Microsoft YaHei,sans-serif" fill="#f8fbf6">'
           f'<text x="28" y="38" font-size="22">{escape(intro)}</text>'
           f'<text x="28" y="70" font-size="16">单位高度 · 从零起 · 宽 2 和 3</text>'
           '<path d="M50 94V242H486" fill="none" stroke="#99c3bf"/>'
           f'<polyline points="{curve}" stroke="#59e4bb" fill="none" stroke-width="4"/>'
           '<path d="M218 110V242M302 110V242" stroke="#f6bf66" stroke-dasharray="5 4"/>'
           f'<g text-anchor="middle">{ticks}<text x="260" y="100" fill="#f6bf66">[{left},{right}]</text></g>'
           f'<text x="28" y="293" font-size="13">KB01 · E3　{label} / {kind}　待审</text></g></svg>')
    return Candidate(channel, "KB01.v1", "E3", "\n".join(voice), svg, voice, captions, shots)


def inspect(item, control):
    expected = candidate(item.channel, control)
    if item != expected:
        raise Insufficient
    original = parse_vtt(expected.version, "subtitle", expected.captions)
    if tuple(c.text for c in original) != item.voice:
        raise Insufficient
    return "human_review"
