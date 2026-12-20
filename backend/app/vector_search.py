"""PG17 exact cosine for small, frozen releases. Inputs come from trusted indexing jobs."""
from collections import Counter
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
import json
from math import hypot, isfinite
import struct

from sqlalchemy import text

from . import bge, math_ties
from .retrieval import Document, Insufficient, _terms, fuse

STRATEGY = "char-bm25.pgvector-exact.rrf60.k5.template.v1"


def digest(value):
    return sha256(json.dumps(value, default=str, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def float32(values, dim):
    """Use the same finite single-precision coordinates in storage and validation."""
    if not 1 <= dim <= 16000 or len(values) != dim:
        raise Insufficient
    try:
        result = struct.unpack(f"!{dim}f", struct.pack(f"!{dim}f", *values))
    except (OverflowError, TypeError, struct.error):
        raise Insufficient from None
    norm = hypot(*result)
    if not isfinite(norm) or not norm:
        raise Insufficient
    return result


@dataclass(frozen=True)
class Pin:
    encoder: str
    dim: int
    inventory_digest: str
    feature_digest: str


def _index_terms(body, encoder):
    terms = _terms(body)
    if terms and encoder == bge.ENCODER:
        terms.update(math_ties.markers(body))
    return terms


def pin(members, docs, encoder, dim, *, analyzer=None):
    """Trusted acceptance freezes only the selected subset. Order is by source and position."""
    if encoder.startswith("lexical:") != (analyzer is not None):
        raise Insufficient
    if analyzer is not None and encoder != analyzer.policy.encoder:
        raise Insufficient
    if not members or not encoder.strip():
        raise Insufficient
    features = []
    for member in members:
        doc = docs.get(member[3])
        if not isinstance(doc, Document) or doc.chunk != member[0]:
            raise Insufficient
        vec = float32(doc.vector, dim)
        source = doc
        if analyzer or encoder == bge.ENCODER:
            bge.checked(vec)
            source = replace(doc, vector=())
        if digest(asdict(source)) != member[4]:
            raise Insufficient
        terms = analyzer.terms(doc.body) if analyzer else _index_terms(doc.body, encoder)
        if not terms:
            raise Insufficient
        features.append((doc.chunk, terms, vec))
    return Pin(encoder, dim, digest(members), digest(features))


def install(conn, release, org, members, docs, encoder, dim, *, analyzer=None):
    """Indexing caller supplies already authorized, frozen metadata. No implicit rebuild or upsert."""
    frozen = pin(members, docs, encoder, dim, analyzer=analyzer)
    if len({m[0] for m in members}) != len(members):
        raise Insufficient
    rows = []
    for m in members:
        doc = docs[m[3]]
        terms = analyzer.terms(doc.body) if analyzer else _index_terms(doc.body, encoder)
        rows.append(dict(release=release, chunk=m[0], dim=dim, version=m[1], location=m[2],
                         source=digest(m), terms=json.dumps(terms), count=terms.total(),
                         vector=json.dumps(float32(doc.vector, dim))))
    with conn.begin_nested():
        added = conn.scalar(text("""
            INSERT INTO p032_v1.index_release
            SELECT id,kind,:encoder,:dim,:size FROM p032_v1.version_ref
            WHERE id=:release AND org_id=:org AND owner_module='04'
              AND kind='retrieval_release' AND digest=:expected
            RETURNING release_id
        """), dict(release=release, encoder=encoder, dim=dim, size=len(rows),
                   org=org, expected=digest(asdict(frozen))))
        if added is None:
            raise Insufficient
        conn.execute(text("""
            INSERT INTO p032_v1.member_feature VALUES
              (:release,:chunk,:dim,:version,:location,:source,CAST(:terms AS jsonb),
               :count,CAST(:vector AS public.vector))
        """), rows)
    return frozen


# Materialize the intersection before evaluating distance. Nothing outside it contributes to BM25.
EXACT = """
    WITH eligible AS MATERIALIZED (
        SELECT f.chunk_id,f.source_digest,f.term_freq,f.token_count,f.embedding
        FROM p032_v1.member_feature f JOIN p032_v1.index_release r USING(release_id,dim)
        WHERE f.release_id=:release AND r.encoder=:encoder AND r.dim=:dim
          AND f.chunk_id=ANY(:ids)
    )
    SELECT chunk_id,source_digest,term_freq,token_count,CAST(embedding AS real[]) AS coords,
           1-(embedding OPERATOR(public.<=>) CAST(:query AS public.vector)) AS similarity
    FROM eligible
"""


def parameters(brief, members):
    frozen = brief.index
    if not members or not frozen or frozen.inventory_digest != digest(members):
        raise Insufficient
    if frozen.encoder == bge.ENCODER or frozen.encoder.startswith("lexical:"):
        bge.checked(float32(brief.query.vector, frozen.dim))
    return dict(release=brief.release, encoder=frozen.encoder, dim=frozen.dim,
                ids=[m[0] for m in members], query=json.dumps(float32(brief.query.vector, frozen.dim)))


def rank(engine, brief, members, k=5):
    return _rank(engine, brief, members, k, probe=False)


def compare_ties(engine, brief, members, k=5):
    """Offline paired experiment over a single verified feature snapshot."""
    if not brief.index or brief.index.encoder != bge.ENCODER:
        raise Insufficient
    return _rank(engine, brief, members, k, probe=True)


def _rank(engine, brief, members, k, *, probe):
    if brief.index and brief.index.encoder.startswith("lexical:"):
        raise Insufficient  # Experimental indexes cannot silently use the production tokenizer.
    params = parameters(brief, members)
    with engine.begin() as conn:
        tokens, cosine = _read_features(conn, brief, members, params)
    signatures = {}
    if brief.index.encoder == bge.ENCODER:
        for key, terms in tokens.items():
            signatures[key] = {term for term in terms if term.startswith("#")}
            for term in signatures[key]:
                del terms[term]
    raw = fuse(tokens, cosine, brief.query, k)
    if probe:
        return raw, math_ties.rerank(raw, brief.query.terms, signatures)
    return raw


def read_features(conn, brief, members):
    return _read_features(conn, brief, members, parameters(brief, members))


def _read_features(conn, brief, members, params):
    conn.execute(text("SET LOCAL statement_timeout='4s'"))
    rows = {row.chunk_id: row for row in conn.execute(text(EXACT), params)}
    tokens, cosine, features = {}, {}, []
    for m in members:
        row = rows.get(m[0])
        if not row or row.source_digest != digest(m):
            raise Insufficient
        terms = Counter(row.term_freq)
        if (any(type(n) is not int or n <= 0 for n in terms.values())
                or terms.total() != row.token_count or not isfinite(row.similarity)):
            raise Insufficient
        tokens[m[0]] = terms
        cosine[m[0]] = row.similarity
        features.append((m[0], terms, float32(row.coords, brief.index.dim)))
    if len(rows) != len(members) or digest(features) != brief.index.feature_digest:
        raise Insufficient
    return tokens, cosine
