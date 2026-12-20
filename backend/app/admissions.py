"""Internal P06 draft preparation. Only trusted, immutable, pre-approved briefs."""
from dataclasses import asdict, dataclass
from uuid import UUID, uuid4

from sqlalchemy import text

from .claims import AcceptedTask, lock_authorized
from .materials import Scope, Permit, current
from .retrieval import Document, Insufficient, Query, prepare, assemble
from . import vector_search
from .vector_search import digest

STRATEGY = "char-bm25.exact-fixture.rrf60.k5.template.v1"


@dataclass(frozen=True)
class Source:
    scope: Scope
    permit: Permit
    parser: UUID


@dataclass(frozen=True)
class Brief:
    sources: tuple[Source, ...]
    release: UUID
    query: Query
    index: vector_search.Pin | None = None
    gateway: bool = False

    @property
    def strategy(self):
        return vector_search.STRATEGY if self.index else STRATEGY

    @property
    def ceiling(self):
        fields = asdict(self)
        if not self.gateway:
            del fields["gateway"]
        if self.index is None:
            del fields["index"]  # Keep the 0005 acceptance digest byte-compatible.
        return digest((self.strategy, fields))


@dataclass(frozen=True)
class Job:
    task: AcceptedTask
    recovery: UUID
    attempt: UUID
    revision: int
    brief: Brief


# Include physical coordinates and the content version, not just chunk IDs.
def inventory(conn, source):
    return tuple(tuple(row) for row in conn.execute(text("""
        SELECT c.id,c.asset_version_id,c.location_id,c.content_ref,r.digest,
               c.parser_ref,c.part_no,l.page_no,l.region_ref,l.track_no,l.start_ms,l.end_ms
        FROM p032_v1.chunk c JOIN p032_v1.location l ON l.id=c.location_id
        JOIN p032_v1.version_ref r ON r.id=c.content_ref
        JOIN p032_v1.version_ref p ON p.id=c.parser_ref
        WHERE c.asset_version_id=:version AND c.parser_ref=:parser
          AND p.kind='parser' AND p.org_id=:org AND r.org_id=:org AND r.kind='text'
        ORDER BY l.loc_no,c.part_no
    """), dict(version=source.scope.version, parser=source.parser, org=source.scope.org)))


def publish_index(conn, release, sources, docs, encoder, dim):
    """Small synthetic release. Caller attests to indexing authority and supplies approved content."""
    ordered = sorted(sources, key=lambda s: s.permit.scope)
    if not ordered or len({s.scope.org for s in ordered}) != 1:
        raise Insufficient
    groups = []
    for s in ordered:
        if current(conn, s.scope) != s.permit:
            raise Insufficient
        groups.append(inventory(conn, s))
    if not all(groups):
        raise Insufficient
    members = tuple(row for group in groups for row in group)
    with conn.begin_nested():
        frozen = vector_search.install(conn, release, ordered[0].scope.org, members, docs, encoder, dim)
        if any(current(conn, s.scope) != s.permit for s in ordered):
            raise Insufficient
    return frozen


def _validated(conn, job, *, states=("running",), writer=True):
    conn.execute(text("SET LOCAL lock_timeout='3s'"))
    task, brief = job.task, job.brief
    if not lock_authorized(conn, task, job.recovery, admissions=True):
        raise Insufficient
    sources = sorted(brief.sources, key=lambda s: s.permit.scope)
    if (not sources or len({s.scope.version for s in sources}) != len(sources)
            or len({s.scope.audience for s in sources}) != 1):
        raise Insufficient
    for s in sources:
        if (s.scope.org != task.org or s.scope.purpose != "admissions"
                or current(conn, s.scope) != s.permit):
            raise Insufficient

    header = conn.execute(text("""
        SELECT g.ceiling_ref,r.digest FROM p032_v1.task_grant g
        JOIN p032_v1.version_ref v ON v.id=g.ceiling_ref
        JOIN p032_v1.version_ref r ON r.id=:release
        JOIN p032_v1.task t ON t.grant_id=g.id
        JOIN p032_v1.attempt a ON a.id=:attempt AND a.step_id=:step
        WHERE g.id=:grant AND v.kind='ceiling' AND v.org_id=:org AND v.digest=:ceiling
          AND r.kind='retrieval_release' AND r.org_id=:org AND r.owner_module='04'
          AND a.can_write=:writer AND a.recovery_id=:recovery
          AND t.status=ANY(:states) AND t.revision=:revision
        FOR UPDATE OF a
    """), dict(release=brief.release, attempt=job.attempt, step=task.step, grant=task.grant,
               org=task.org, ceiling=brief.ceiling, recovery=job.recovery,
               revision=job.revision, states=list(states), writer=writer)).one_or_none()
    if not header:
        raise Insufficient
    groups = [inventory(conn, s) for s in sources]
    members = tuple(row for group in groups for row in group)
    expected = brief.index.inventory_digest if brief.index else header.digest
    if not all(groups) or digest(members) != expected:
        raise Insufficient
    return header.ceiling_ref, members


def _store(conn, job, ceiling, members, draft):
    params = dict(sid=uuid4(), rid=uuid4(), release=job.brief.release, ceiling=ceiling,
                  fingerprint=digest((job.brief.ceiling, members)), count=len(members),
                  task=job.task.task, step=job.task.step, attempt=job.attempt,
                  strategy=job.brief.strategy, channel=job.brief.query.channel,
                  copy=digest((draft.copy, draft.basis)))
    conn.execute(text("""
        INSERT INTO p032_v1.allowed_set VALUES (:sid,:release,:ceiling,:fingerprint,:count)
    """), params)
    conn.execute(text("""
        INSERT INTO p032_v1.allowed_source VALUES (:sid,:version,:scope,:rev)
    """), [dict(sid=params["sid"], version=s.scope.version, scope=s.permit.scope, rev=s.permit.rev)
           for s in job.brief.sources])
    conn.execute(text("""
        INSERT INTO p032_v1.allowed_member VALUES (:sid,:version,:chunk,:location)
    """), [dict(sid=params["sid"], chunk=m[0], version=m[1], location=m[2]) for m in members])
    conn.execute(text("""
        INSERT INTO p032_v1.retrieval VALUES
          (:rid,:task,:step,:attempt,:sid,:strategy,:channel,:copy,statement_timestamp())
    """), params)
    lanes = dict(vars(draft.ranks), basis=tuple((key, None) for key in draft.basis))
    conn.execute(text("""
        INSERT INTO p032_v1.retrieval_item VALUES (:rid,:sid,:lane,:pos,:chunk,:score)
    """), [dict(rid=params["rid"], sid=params["sid"], lane=lane, pos=pos, chunk=chunk, score=score)
           for lane, rows in lanes.items() for pos, (chunk, score) in enumerate(rows, 1)])
    return params["rid"]


def prepare_sources(engine, job: Job, read):
    """The reader resolves content versions, never caller-provided text. No network handoff."""
    with engine.begin() as conn:
        ceiling, members = _validated(conn, job)
    ranking = None
    if job.brief.index:
        ranking = vector_search.rank(engine, job.brief, members)
        if job.brief.query.target not in dict(ranking.fused):
            raise Insufficient
        with engine.begin() as conn:
            if _validated(conn, job) != (ceiling, members):
                raise Insufficient
        required = {*job.brief.query.conditions, job.brief.query.target}
        selected = [row for row in members if row[0] in required]
        if len(selected) != len(required):
            raise Insufficient
    else:
        selected = members
    docs = []
    for chunk, _, _, ref, expected, *_ in selected:
        try:
            doc = read(ref)
            if not isinstance(doc, Document) or doc.chunk != chunk or digest(asdict(doc)) != expected:
                raise Insufficient
        except (KeyError, ValueError):
            raise Insufficient from None
        docs.append(doc)
    draft = (assemble(tuple(docs), job.brief.query, ranking) if ranking
             else prepare(tuple(docs), job.brief.query))
    return ceiling, members, tuple(docs), draft


def _prepare(engine, job: Job, read):
    ceiling, members, _, draft = prepare_sources(engine, job, read)
    with engine.begin() as conn:
        if _validated(conn, job) != (ceiling, members):
            raise Insufficient
        rid = _store(conn, job, ceiling, members, draft)
        # Locks serialize revocations but cannot stop the clock.
        if not lock_authorized(conn, job.task, job.recovery, admissions=True) or any(
                current(conn, s.scope) != s.permit for s in job.brief.sources):
            raise Insufficient
        conn.execute(text("UPDATE p032_v1.attempt SET can_write=false WHERE id=:id"),
                     dict(id=job.attempt))
        conn.execute(text("""
            UPDATE p032_v1.task SET status='succeeded',revision=revision+1 WHERE id=:id
        """), dict(id=job.task.task))
    return rid, draft


def run(engine, job: Job, read):
    """Close only the matching live attempt on a definitive rejection. DB faults propagate."""
    if job.brief.gateway:
        raise Insufficient
    try:
        return _prepare(engine, job, read)
    except Insufficient:
        with engine.begin() as conn:
            conn.execute(text("SET LOCAL lock_timeout='3s'"))
            # Lock task before attempt, as in claim. Never invalidate on a mismatched envelope.
            params = dict(task=job.task.task, step=job.task.step, grant=job.task.grant,
                          recovery=job.recovery, attempt=job.attempt, rev=job.revision,
                          ceiling=job.brief.ceiling)
            matched = conn.scalar(text("""
                SELECT t.id FROM p032_v1.task t
                JOIN p032_v1.task_grant g ON g.id=t.grant_id
                JOIN p032_v1.version_ref v ON v.id=g.ceiling_ref
                JOIN p032_v1.task_step s ON s.task_id=t.id
                WHERE t.id=:task AND t.status='running' AND t.revision=:rev
                  AND g.id=:grant AND g.purpose='admissions' AND g.action_key='prepare_draft'
                  AND s.id=:step AND v.digest=:ceiling FOR UPDATE OF t
            """), params)
            if matched and conn.scalar(text("""
                UPDATE p032_v1.attempt SET can_write=false
                WHERE id=:attempt AND step_id=:step AND recovery_id=:recovery AND can_write
                RETURNING id
            """), params):
                conn.execute(text("""
                    UPDATE p032_v1.task SET status='invalid',revision=revision+1 WHERE id=:task
                """), params)
        raise
