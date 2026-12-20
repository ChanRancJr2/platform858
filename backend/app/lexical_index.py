"""Paired experiment over frozen, authorized releases. No dispatch or automatic fallback."""
from collections import Counter
from dataclasses import asdict, dataclass, replace
from typing import Callable

from sqlalchemy import text

from . import bge, math_ties, vector_search as pg
from .embedding_index import _recheck
from .lexical import Policy, VARIANTS, analyze, score_library
from .retrieval import Insufficient, bm25, fuse


@dataclass(frozen=True)
class Analyzer:
    policy: Policy
    cut: Callable
    okapi: Callable

    def terms(self, body):
        return Counter({name + "/" + token: count
                        for name, lane in analyze(body, self.policy, self.cut).items()
                        for token, count in lane.items()})


def freeze(c, sources, members, features, analyzer):
    """Validate current sources. The paired comparison additionally checks vector equality."""
    ordered = sorted(sources, key=lambda s: s.permit.scope)
    _recheck(c, ordered, members)
    frozen = pg.pin(members, features, analyzer.policy.encoder, bge.DIM, analyzer=analyzer)
    _recheck(c, ordered, members)
    return frozen


def publish(c, release, sources, members, features, analyzer):
    ordered = sorted(sources, key=lambda s: s.permit.scope)
    with c.begin_nested():
        _recheck(c, ordered, members)
        frozen = pg.install(c, release, ordered[0].scope.org, members, features,
                            analyzer.policy.encoder, bge.DIM, analyzer=analyzer)
        _recheck(c, ordered, members)
    return frozen


def _release(c, org, release, pin):
    row = c.execute(text("""
        SELECT r.digest FROM p032_v1.version_ref r
        JOIN p032_v1.index_release i ON i.release_id=r.id
        WHERE r.id=:id AND r.org_id=:org AND r.owner_module='04'
          AND r.kind='retrieval_release' AND i.encoder=:encoder AND i.dim=:dim
    """), dict(id=release, org=org, encoder=pin.encoder, dim=pin.dim)).scalar_one_or_none()
    if row != pg.digest(asdict(pin)):
        raise Insufficient


def _split(tokens, name):
    prefix = name + "/"
    return {key: Counter({term[len(prefix):]: n for term, n in values.items()
                          if term.startswith(prefix)}) for key, values in tokens.items()}


@dataclass(frozen=True)
class Observation:
    rankings: dict
    scores: dict
    query_terms: dict


EXPLICIT_VERSION = "explicit.v1"
_SUBJECTS = frozenset(("答疑", "模考", "录像"))


def explicit_order(ranking, query, terms, tokens):
    """Offline probe only. Stable partition within k, preserving all original RRF values."""
    if any(word in query for word in ("不", "未", "无", "非", "除", "没有")):
        return ranking
    subjects = set(terms) & _SUBJECTS
    if len(subjects) > 1:
        return ranking
    atoms = {s for s in terms if s.startswith("@")}
    wanted = atoms | subjects
    if not wanted:
        return ranking

    def matches(row):
        candidate = tokens[row[0]]
        return wanted <= candidate.keys()

    # A match only chooses order. It does not establish polarity or the right to cite a fact.
    return replace(ranking, fused=tuple(sorted(ranking.fused, key=matches, reverse=True)))


def compare(engine, brief, members, release, pin, analyzer, k=5):
    """Reject stale scopes, incomplete releases or mixed vectors before scoring either side."""
    sources = sorted(brief.sources, key=lambda s: s.permit.scope)
    if (not brief.index or brief.index.encoder != bge.ENCODER
            or pin.encoder != analyzer.policy.encoder or pin.dim != bge.DIM
            or pin.inventory_digest != brief.index.inventory_digest):
        raise Insufficient
    candidate = replace(brief, release=release, index=pin)
    with engine.begin() as c:
        _recheck(c, sources, members)
        for spec in (brief, candidate):
            _release(c, sources[0].scope.org, spec.release, spec.index)
        original, cosine = pg.read_features(c, brief, members)
        combined, other = pg.read_features(c, candidate, members)
        if cosine != other or c.scalar(text("""
            SELECT count(*) FROM p032_v1.member_feature a
            JOIN p032_v1.member_feature b USING(chunk_id)
            WHERE a.release_id=:base AND b.release_id=:candidate AND a.chunk_id=ANY(:ids)
              AND a.embedding OPERATOR(public.=) b.embedding
        """), dict(base=brief.release, candidate=release, ids=list(original))) != len(members):
            raise Insufficient
        _recheck(c, sources, members)
        signatures = {}
        for key, tokens in original.items():
            signatures[key] = {t for t in tokens if t.startswith("#")}
            for marker in signatures[key]:
                del tokens[marker]
        q = brief.query
        queries = analyze(q.terms, analyzer.policy, analyzer.cut)
        ranks = {"char": fuse(original, cosine, q, k)}
        scores = {}
        for name in VARIANTS:
            tokens = _split(combined, name)
            terms = sorted(queries[name])
            if not all(tokens.values()):
                raise Insufficient
            scores[name] = bm25(tokens, terms)
            ranks[name] = fuse(tokens, cosine, q, k, terms=terms, lexical=scores[name])
            if name == "aliases":
                scores["library"] = score_library(tokens, terms, analyzer.okapi)
                ranks["library"] = fuse(tokens, cosine, q, k, terms=terms, lexical=scores["library"])
                ranks["ties"] = math_ties.rerank(ranks[name], q.terms, signatures)
                ranks["explicit"] = explicit_order(ranks["ties"], q.terms, terms, tokens)
        _recheck(c, sources, members)
        return Observation(ranks, scores, queries)
