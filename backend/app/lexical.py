"""Frozen offline lexical variants. Query and passage processing share the same policy."""
from collections import Counter
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from math import isfinite
import re
import unicodedata

from . import bge, lexical_runtime
from .retrieval import Insufficient, _terms


_NUM = r"[+-]? *[0-9]+(?:\.[0-9]+)?"
_PATTERN = re.compile(
    rf"[\[(] *{_NUM} *, *{_NUM} *[\])]|[+-] *[0-9]+(?:\.[0-9]+)?|第 *[0-9]+ *题|[0-9]+(?:\.[0-9]+)?"
)
_TEXT = re.compile(r"[一-鿿]+|[a-z]+")
VARIANTS = ("protected", "domain", "aliases")


@dataclass(frozen=True)
class Policy:
    words: tuple[str, ...] = ("答疑", "解惑", "模考", "回放", "录像", "等宽", "平顶", "卷积", "基础班")
    aliases: tuple[tuple[str, str], ...] = (("解惑", "答疑"), ("回放", "录像"))

    @property
    def encoder(self):
        version = ("lexical.v1.nfkc.precise.no-hmm.freq100000", unicodedata.unidata_version,
                   _PATTERN.pattern, _TEXT.pattern, VARIANTS, asdict(self), bge.ENCODER,
                   lexical_runtime.JIEBA, lexical_runtime.OKAPI)
        return "lexical:" + sha256(json.dumps(version, sort_keys=True).encode()).hexdigest()


def _parts(text):
    if not isinstance(text, str) or not text.strip() or len(text) > 8192:
        raise Insufficient
    value = unicodedata.normalize("NFKC", text).casefold().replace("−", "-")
    start = 0
    for match in _PATTERN.finditer(value):
        yield False, value[start:match.start()]
        yield True, "@" + match.group().replace(" ", "")
        start = match.end()
    yield False, value[start:]


def protected(text):
    result = Counter()
    for math, fragment in _parts(text):
        result.update([fragment] if math else _terms(fragment))
    return result


def analyze(text, policy, cut):
    chars, words = Counter(), Counter()
    for math, fragment in _parts(text):
        if math:
            chars[fragment] += 1
            words[fragment] += 1
        else:
            chars.update(_terms(fragment))
            for piece in _TEXT.findall(fragment):
                words.update(cut(piece))
    if not chars or not words:
        raise Insufficient
    aliases = dict(policy.aliases)
    canonical = Counter()
    for term, count in words.items():
        canonical[aliases.get(term, term)] += count
    return dict(protected=chars, domain=words, aliases=canonical)


def score_library(tokens, terms, okapi):
    """Use the same admitted documents, unique query terms, k1 and b as the local baseline."""
    corpus = [sorted(freq.elements()) for freq in tokens.values()]
    if not corpus or not all(corpus):
        raise Insufficient
    model = okapi(corpus, k1=1.2, b=.75, epsilon=.25)
    if model is None:
        raise Insufficient
    scores = model.get_scores(sorted(set(terms)))
    if len(scores) != len(tokens) or not all(isfinite(v) for v in scores):
        raise Insufficient
    return {key: float(value) for key, value in zip(tokens, scores, strict=True)}
