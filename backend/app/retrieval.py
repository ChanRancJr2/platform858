"""Closed-world retrieval over one authorized snapshot. No external inference."""
from collections import Counter
from dataclasses import dataclass
from math import fsum, hypot, isfinite, log1p
import re
from uuid import UUID


class Insufficient(Exception):
    """Do not reveal which resource or permission was missing."""


@dataclass(frozen=True)
class Document:
    chunk: UUID
    body: str
    vector: tuple[float, ...]


@dataclass(frozen=True)
class Query:
    """Server-approved brief and ordered fact dependencies. Never infer grants from text."""
    terms: str
    vector: tuple[float, ...]
    target: UUID
    conditions: tuple[UUID, ...]
    channel: str


Lane = tuple[tuple[UUID, float], ...]


@dataclass(frozen=True)
class Ranking:
    lexical: Lane
    cosine: Lane
    fused: Lane


@dataclass(frozen=True)
class Draft:
    ranks: Ranking
    basis: tuple[UUID, ...]
    copy: str


def _terms(body):
    return Counter(re.findall(r"[一-鿿]|[a-z0-9]+", body.casefold()))


def _unit(vector, dim):
    norm = hypot(*vector)
    if len(vector) != dim or not isfinite(norm) or not norm:
        raise Insufficient
    return tuple(x / norm for x in vector)


def rank(docs: tuple[Document, ...], query: Query, k: int) -> Ranking:
    """BM25 and exact cosine on the same members. Positive hits only, stable UUID ties."""
    dim = len(query.vector)
    q = _unit(query.vector, dim)
    tokens = {d.chunk: _terms(d.body) for d in docs}
    if len(tokens) != len(docs):
        raise Insufficient
    cosine = {d.chunk: fsum(a*b for a, b in zip(q, _unit(d.vector, dim), strict=True)) for d in docs}
    return fuse(tokens, cosine, query, k)


def bm25(tokens, terms):
    n = len(tokens)
    avg = sum(t.total() for t in tokens.values()) / n
    df = Counter(term for t in tokens.values() for term in t)
    idf = {w: log1p((n - df[w] + .5) / (df[w] + .5)) for w in terms}
    lexical = {}
    for key, t in tokens.items():
        penalty = 1.2 * (.25 + .75 * t.total() / avg)
        lexical[key] = fsum(idf[w] * t[w] * 2.2 / (t[w] + penalty) for w in terms)
    return lexical


def fuse(tokens, cosine, query: Query, k: int, *, terms=None, lexical=None) -> Ranking:
    """Shared BM25 and fusion. A missing member in either lane invalidates the whole round."""
    n = len(tokens)
    terms = sorted(_terms(query.terms) if terms is None else set(terms))
    if (not 1 <= k <= 100 or not terms or not n or tokens.keys() != cosine.keys()
            or not all(tokens.values()) or not all(isfinite(v) for v in cosine.values())):
        raise Insufficient
    if lexical is None:
        lexical = bm25(tokens, terms)
    if tokens.keys() != lexical.keys() or not all(isfinite(v) for v in lexical.values()):
        raise Insufficient

    def top(scores):
        return tuple(sorted(((key, val) for key, val in scores.items() if val > 0),
                            key=lambda item: (-item[1], item[0]))[:k])

    left, right = top(lexical), top(cosine)
    fused = Counter()
    for lane in (left, right):
        for pos, (key, _) in enumerate(lane, 1):
            fused[key] += 1 / (60 + pos)
    if not fused:
        raise Insufficient
    return Ranking(left, right, top(fused))


_TEMPLATES = {
    "XHS": "备考笔记｜{}\n想看具体安排？可以私信咨询。",
    "DY": "口播｜{}\n结尾字幕｜有疑问，欢迎留言。",
    "WX": "课程说明\n{}\n如需了解课程安排，请回复具体问题。",
    "ZH": "如何理解这点？\n{}\n你还想了解哪个细节？",
    "BILI": "讲解提纲\n{}\n片尾｜欢迎在评论区留下问题。",
}


def prepare(docs: tuple[Document, ...], query: Query, k: int = 5) -> Draft:
    return assemble(docs, query, rank(docs, query, k))


def assemble(docs: tuple[Document, ...], query: Query, ranking: Ranking) -> Draft:
    by_id = {d.chunk: d.body for d in docs}
    basis = (*query.conditions, query.target)
    if (query.channel not in _TEMPLATES or query.target not in dict(ranking.fused)
            or len(set(basis)) != len(basis) or not set(basis) <= by_id.keys()):
        raise Insufficient
    facts = "，".join(by_id[key] for key in basis)
    return Draft(ranking, basis, _TEMPLATES[query.channel].format(facts))


def check_draft(approved: Draft, copy: str, citations: tuple[UUID, ...]) -> bool:
    """Strict fixture verifier. No semantic equivalence or publication authority."""
    return copy == approved.copy and citations == approved.basis
