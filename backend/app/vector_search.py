"""PG17 exact cosine for small, frozen releases. Inputs come from trusted indexing jobs."""
from collections import Counter
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from math import hypot, isfinite
import struct

from sqlalchemy import text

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


def pin(members, docs, encoder, dim):
    """Trusted acceptance freezes only the selected subset. Order is by source and position."""
    if not members or not encoder.strip():
        raise Insufficient
    features = []
    for member in members:
        doc = docs.get(member[3])
        if not isinstance(doc, Document) or doc.chunk != member[0]:
            raise Insufficient
        vec = float32(doc.vector, dim)
        terms = _terms(doc.body)
        if digest(asdict(doc)) != member[4] or not terms:
            raise Insufficient
        features.append((doc.chunk, terms, vec))
    return Pin(encoder, dim, digest(members), digest(features))


def install(conn, release, org, members, docs, encoder, dim):
    """Indexing caller supplies already authorized, frozen metadata. No implicit rebuild or upsert."""
    frozen = pin(members, docs, encoder, dim)
    if len({m[0] for m in members}) != len(members):
        raise Insufficient
    rows = []
    for m in members:
        doc = docs[m[3]]
        terms = _terms(doc.body)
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
    return dict(release=brief.release, encoder=frozen.encoder, dim=frozen.dim,
                ids=[m[0] for m in members], query=json.dumps(float32(brief.query.vector, frozen.dim)))


def rank(engine, brief, members, k=5):
    params = parameters(brief, members)
    with engine.begin() as conn:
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
    return fuse(tokens, cosine, brief.query, k)
