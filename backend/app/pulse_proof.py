"""Check one controlled explanation grammar. Never execute or simplify model expressions."""

import re
from fractions import Fraction
from unicodedata import normalize

from .media_review import plateau

CONTAINED = re.compile(
    r"平顶区间\[(\d{1,3}),(\d{1,3})\],最高值(\d{1,3})。"
    r"短矩形宽(\d{1,3})在平移量t∈\[(\d{1,3}),(\d{1,3})\]时其支撑\[t-(\d{1,3}),t\]"
    r"完全落入长矩形支撑\[0,(\d{1,3})\]内,故交集长度恒为(\d{1,3})达到最大〔([^〔〕]{1,20})〕[。.]?",
    re.ASCII,
)


def verify_overlap(answer, a, b, reference):
    """Intervals [t-short,t] and [0,long] have maximum overlap iff short <= t <= long."""
    if not isinstance(answer, str) or len(answer) > 512 or a == b:
        return False
    line = re.sub(r"\s+", "", normalize("NFKC", answer)).replace("−", "-")
    match = CONTAINED.fullmatch(line)
    if not match or match[10] != reference:
        return False
    values = match.groups()[:-1]
    if any(n.startswith("0") for n in values):
        return False
    left, right, height, short, start, end, width, long, overlap = map(int, values)
    if (short, long) != tuple(sorted((a, b))) or (left, right) != plateau(a, b):
        return False
    if (left, right) != (start, end) or (start, end) != (width, long) or width != short:
        return False
    if height != short or overlap != height:
        return False
    # Analytic inclusion above covers the full interval. Probe both endpoints, center and exterior.
    for t in (start, end, Fraction(start + end, 2), start - Fraction(1, 2), end + Fraction(1, 2)):
        length = max(0, min(t, long) - max(0, t - width))
        if (length == height) != (start <= t <= end):
            return False
    return True
