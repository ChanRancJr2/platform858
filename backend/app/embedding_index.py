"""Trusted, bounded admissions indexing. The caller freezes the approved inventory first."""
from dataclasses import asdict, replace

from sqlalchemy import text

from . import bge
from .admissions import Brief, inventory, publish_index
from .materials import current
from .retrieval import Document, Insufficient
from .vector_search import digest, pin


def _recheck(c, sources, approved):
    c.execute(text("SET LOCAL lock_timeout='3s'"))
    if (not sources or not approved or len({s.scope.org for s in sources}) != 1
            or len({s.scope.audience for s in sources}) != 1
            or len({s.scope.version for s in sources}) != len(sources)):
        raise Insufficient
    groups = []
    for s in sources:
        if s.scope.purpose != "admissions" or current(c, s.scope) != s.permit:
            raise Insufficient
        groups.append(inventory(c, s))
    if not all(groups) or tuple(row for group in groups for row in group) != approved:
        raise Insufficient


def build(engine, sources, approved, read, model: bge.Bge):
    """Hold shared permits for one local batch. No remote readers or model loading here."""
    ordered = sorted(sources, key=lambda s: s.permit.scope)
    docs = {}
    for offset in range(0, len(approved), bge.BATCH):
        with engine.begin() as c:
            _recheck(c, ordered, approved)
            batch = approved[offset:offset+bge.BATCH]
            raw = []
            for chunk, _, _, ref, expected, *_ in batch:
                try:
                    doc = read(ref)
                except (KeyError, ValueError):
                    raise Insufficient from None
                if (not isinstance(doc, Document) or doc.vector != () or doc.chunk != chunk
                        or digest(asdict(doc)) != expected):
                    raise Insufficient
                raw.append(doc)
            _recheck(c, ordered, approved)
            vectors = model.passages([doc.body for doc in raw])
            if len(vectors) != len(batch):
                raise Insufficient
            for row, doc, vector in zip(batch, raw, vectors, strict=True):
                docs[row[3]] = replace(doc, vector=bge.checked(vector))
            _recheck(c, ordered, approved)
    return pin(approved, docs, bge.ENCODER, bge.DIM), docs


def publish(c, release, sources, approved, features):
    ordered = sorted(sources, key=lambda s: s.permit.scope)
    _recheck(c, ordered, approved)
    return publish_index(c, release, ordered, features, bge.ENCODER, bge.DIM)


def brief_for(c, sources, approved, release, frozen, query, model: bge.Bge, *, gateway=True):
    """Compile an already approved query before sealing its task grant. No user vector input."""
    ordered = tuple(sorted(sources, key=lambda s: s.permit.scope))
    if (query.vector != () or frozen.encoder != bge.ENCODER or frozen.dim != bge.DIM
            or frozen.inventory_digest != digest(approved)):
        raise Insufficient
    _recheck(c, ordered, approved)
    compiled = replace(query, vector=bge.checked(model.query(query.terms)))
    _recheck(c, ordered, approved)
    return Brief(ordered, release, compiled, frozen, gateway)
