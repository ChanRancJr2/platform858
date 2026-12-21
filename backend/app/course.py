"""Original-time decisions over trusted, annotated course releases. No inference."""

from dataclasses import dataclass
from itertools import combinations

from .evidence_checks import Control, Span, gaps
from .media_review import plateau
from .retrieval import Insufficient


@dataclass(frozen=True)
class Chapter:
    source: str
    topic: str
    widths: tuple[int, int]
    start: int
    end: int
    cuts: tuple[int, ...]

    def __post_init__(self):
        plateau(*self.widths)
        if not self.topic or not self.source or not self.cuts or self.start < 0:
            raise ValueError("chapter")
        bounds = (*self.cuts, self.end)
        if (
            self.cuts[0] != self.start
            or any(type(t) is not int for t in bounds)
            or any(x >= y for x, y in zip(bounds, bounds[1:]))
        ):
            raise ValueError("timeline")

    def missing(self, selected):
        return gaps(Span(self.source, "picture", self.start, self.end), selected)

    @property
    def highlight(self):
        a, b = plateau(*self.widths)
        return f"尖顶 t={a}" if a == b else f"平顶 [{a},{b}]"


def chapters(version, cues, control: Control):
    """Join adjacent teacher-annotated shots by concept and parameters, never across gaps."""
    if not control.permits():
        raise Insufficient
    result = []
    for start, end, topic, widths in cues:
        last = result[-1] if result else None
        if last and last.end > start:
            raise ValueError("overlap")
        if last and (last.end, last.topic, last.widths) == (start, topic, widths):
            result[-1] = Chapter(version, topic, widths, last.start, end, last.cuts + (start,))
        else:
            result.append(Chapter(version, topic, widths, start, end, (start,)))
    return tuple(result)


def related(chapters):
    """Surface structural near matches. Do not collapse different numerical examples."""
    for a, b in combinations(chapters, 2):
        if a.topic == b.topic:
            yield a, b, "similar" if sorted(a.widths) == sorted(b.widths) else "variant"


def stamp(ms):
    if type(ms) is not int or not 0 <= ms < 360000000:
        raise ValueError("timestamp")
    seconds, ms = divmod(ms, 1000)
    return f"{seconds // 3600:02}:{seconds // 60 % 60:02}:{seconds % 60:02}.{ms:03}"


def remap(cues, source, edits):
    """Preserve complete speech when moving source-time ranges to a new playback clock."""
    out, cursor = [], 0
    for begin, end in edits:
        if not 0 <= begin < end:
            raise ValueError("range")
        for cue in cues:
            s = cue.span
            if s.source_version != source:
                raise Insufficient
            if s.start < end and s.end > begin:
                if s.start < begin or s.end > end:
                    raise ValueError("speech cut")
                out.append((cursor + s.start - begin, cursor + s.end - begin, cue.text))
        cursor += end - begin
    return out


def vtt(cues):
    return "WEBVTT\n\n" + "\n\n".join(f"{stamp(a)} --> {stamp(b)}\n{line}" for a, b, line in cues) + "\n"
