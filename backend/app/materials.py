"""Whole-file scope gate for trusted backend callers, not a public authorization API."""
from dataclasses import asdict, dataclass
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine


@dataclass(frozen=True)
class Scope:
    org: UUID
    version: UUID
    purpose: str
    audience: UUID


@dataclass(frozen=True)
class Permit:
    scope: UUID
    rev: int


class DecisionConflict(Exception):
    """Stale revision, wrong organization or incomplete evidence."""


_SCOPE = """
    FROM p032_v1.permit_scope s
    JOIN p032_v1.asset_version v ON v.id=s.asset_version_id
    JOIN p032_v1.asset a ON a.id=v.asset_id
    JOIN p032_v1.applicability u ON u.id=s.applies_to
    WHERE a.org_id=:org AND u.org_id=:org AND v.id=:version
      AND s.purpose=:purpose AND s.applies_to=:audience
"""


def _lock(conn, wanted, *, write):
    conn.execute(text("SET LOCAL lock_timeout = '3s'"))
    lock = " FOR UPDATE OF s" if write else " FOR SHARE OF s"
    return conn.execute(text("SELECT s.id, s.current_rev " + _SCOPE + lock),
                        asdict(wanted)).one_or_none()


def decide(conn: Connection, wanted: Scope, *, expected: int, allow: bool,
           person: UUID, reason: UUID, scan: UUID | None = None,
           until: datetime | None = None) -> Permit:
    """Caller owns the transaction and must have approved the operator's authority."""
    if not conn.in_transaction():
        raise RuntimeError("decision requires a transaction")
    # Keep the append, pointer and suspension atomic even if the caller catches a conflict.
    with conn.begin_nested():
        return _append(conn, wanted, expected, allow, person, reason, scan, until)


def _append(conn, wanted, expected, allow, person, reason, scan, until):
    row = _lock(conn, wanted, write=True)
    if not row or (row.current_rev or 0) != expected:
        raise DecisionConflict("scope missing or changed")
    if type(allow) is not bool or allow != (scan is None):
        raise DecisionConflict("a refusal must register its review")
    values = dict(org=wanted.org, scope=row.id, rev=expected + 1, prev=row.current_rev,
                  allow=allow, person=person, reason=reason, until=until)
    inserted = conn.scalar(text("""
        INSERT INTO p032_v1.permit_decision
            (scope_id, rev, prev_rev, is_allowed, valid_from, valid_until,
             person_id, reason_ref, recorded_at)
        SELECT :scope, :rev, :prev, :allow, statement_timestamp(), :until,
               p.id, e.id, statement_timestamp()
        FROM p032_v1.person p JOIN p032_v1.evidence e ON p.org_id=e.org_id
        WHERE p.id=:person AND p.org_id=:org AND e.id=:reason
          AND e.object_ref=:scope AND e.kind='permit_reason'
        RETURNING rev
    """), values)
    if inserted is None:
        raise DecisionConflict("missing person or reason")
    if not allow:
        recorded = conn.scalar(text("""
            INSERT INTO p032_v1.suspension (id, scope_id, rev, scan_ref)
            SELECT :id, :scope, :rev, id FROM p032_v1.evidence
            WHERE id=:scan AND org_id=:org AND object_ref=:scope AND kind='suspension_scan'
            RETURNING rev
        """), dict(values, id=uuid4(), scan=scan))
        if recorded is None:
            raise DecisionConflict("missing suspension evidence")
    conn.execute(text("""
        UPDATE p032_v1.permit_scope SET current_rev=:rev WHERE id=:scope
    """), values)
    return Permit(row.id, inserted)


def current(conn: Connection, wanted: Scope) -> Permit | None:
    # Re-read in a separate statement after any lock wait at READ COMMITTED.
    row = _lock(conn, wanted, write=False)
    if not row or not row.current_rev:
        return None
    allowed = conn.scalar(text("""
        SELECT is_allowed FROM p032_v1.permit_decision
        WHERE scope_id=:scope AND rev=:rev AND valid_from <= statement_timestamp()
          AND (valid_until IS NULL OR statement_timestamp() < valid_until)
    """), dict(scope=row.id, rev=row.current_rev))
    return Permit(row.id, row.current_rev) if allowed else None


def recheck_locked(conn: Connection, permits: set[Permit]) -> set[Permit]:
    """Final clock check only. Every returned scope must already have passed current() in this transaction."""
    if not permits:
        return set()
    rows = conn.execute(text("""
        SELECT s.id, s.current_rev FROM p032_v1.permit_scope s
        JOIN p032_v1.permit_decision d ON d.scope_id=s.id AND d.rev=s.current_rev
        WHERE s.id=ANY(:ids) AND d.is_allowed AND d.valid_from <= statement_timestamp()
          AND (d.valid_until IS NULL OR statement_timestamp() < d.valid_until)
    """), {"ids": [p.scope for p in permits]})
    return permits.intersection(Permit(r.id, r.current_rev) for r in rows)


@dataclass(frozen=True)
class Candidate:
    permit: Permit
    parser: UUID
    chunks: tuple[UUID, ...]


@dataclass(frozen=True)
class Source:
    chunk: UUID
    location: UUID
    page: int | None
    content: UUID


def candidates(engine: Engine, wanted: Scope, parser: UUID, cache=None) -> Candidate | None:
    """Internal page of candidate IDs only. Never give a caller cached content."""
    with engine.begin() as conn:
        permit = current(conn, wanted)
    if not permit:
        return None
    # No Redis I/O while holding a database lock. The scope ID fixes version, purpose and audience.
    key = f"858:segments:v1:{wanted.org}:{permit.scope}:{permit.rev}:{parser}"
    if cache is not None:
        chunks = cache.read(key)
        if chunks is not None:
            return Candidate(permit, parser, chunks)
    with engine.begin() as conn:
        if current(conn, wanted) != permit:
            return None
        chunks = tuple(conn.scalars(text("""
            SELECT c.id FROM p032_v1.chunk c
            JOIN p032_v1.location l ON l.id=c.location_id
            WHERE c.asset_version_id=:version AND c.parser_ref=:parser
            ORDER BY l.loc_no, c.part_no LIMIT 100
        """), dict(version=wanted.version, parser=parser)))
    if cache is not None:
        cache.write(key, chunks)
    return Candidate(permit, parser, chunks)


def input_sources(conn: Connection, wanted: Scope, parser: UUID,
                  candidate: Candidate) -> tuple[Source, ...]:
    """Check again inside the caller's short input-preparation transaction."""
    if not conn.in_transaction():
        raise RuntimeError("input preparation requires a transaction")
    if parser != candidate.parser or current(conn, wanted) != candidate.permit:
        return ()
    if not 0 < len(candidate.chunks) <= 100:
        return ()
    result = tuple(Source(*row) for row in conn.execute(text("""
        SELECT c.id, l.id, l.page_no, c.content_ref
        FROM p032_v1.chunk c JOIN p032_v1.location l ON l.id=c.location_id
        JOIN p032_v1.version_ref r ON r.id=c.content_ref
        JOIN p032_v1.version_ref p ON p.id=c.parser_ref
        WHERE c.asset_version_id=:version AND c.parser_ref=:parser
          AND p.org_id=:org AND r.org_id=:org AND c.id=ANY(:chunks)
        ORDER BY l.loc_no, c.part_no
    """), dict(org=wanted.org, parser=parser, version=wanted.version,
               chunks=list(candidate.chunks))))
    return result if len(result) == len(candidate.chunks) else ()
