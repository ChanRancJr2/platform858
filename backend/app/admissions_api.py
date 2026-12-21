"""Test-only, session-bound readback of one internally prepared draft."""
from dataclasses import dataclass
from hashlib import sha256
import re
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from .admissions import Job, digest
from .claims import lock_authorized
from .materials import current
from .snapshots import COOKIE


@dataclass(frozen=True)
class DraftAccess:
    engine: Engine
    job: Job
    copy: str

    def revision(self):
        try:
            with self.engine.begin() as conn:
                conn.execute(text("SET LOCAL statement_timeout='2s'"))
                return conn.scalar(text("""
                    SELECT version_num FROM public.platform858_revision
                    WHERE (NOT :gateway OR (version_num IN ('0007','0008','0009','0010','0011','0012') AND
                          has_table_privilege(to_regclass('p032_v1.candidate_handoff'),'SELECT')))
                      AND version_num IN ('0005','0006','0007','0008','0009','0010','0011','0012') AND (NOT :indexed OR version_num IN ('0006','0007','0008','0009','0010','0011','0012'))
                      AND NOT EXISTS (
                        SELECT 1 FROM unnest(ARRAY[
                            'web_session','account','identity_scope','identity_decision','task',
                            'task_step','task_grant','grant_identity','grant_revocation',
                            'recovery_batch','evidence','asset','asset_version','applicability',
                            'permit_scope','permit_decision','allowed_set','allowed_member',
                            'allowed_source','retrieval','retrieval_item','version_ref','location'
                        ]) AS required(rel)
                        WHERE has_table_privilege(to_regclass('p032_v1.' || rel),'SELECT') IS NOT TRUE
                    )
                """), dict(indexed=self.job.brief.index is not None, gateway=self.job.brief.gateway))
        except SQLAlchemyError:
            return None


def _read(conn, access, rid, token):
    job = access.job
    task, brief = job.task, job.brief
    conn.execute(text("SET LOCAL lock_timeout='2s'"))
    conn.execute(text("SET LOCAL statement_timeout='4s'"))
    hidden = HTTPException(404, "not visible")
    if brief.index and conn.scalar(text("SELECT version_num FROM public.platform858_revision")) not in ("0006","0007","0008","0009","0010","0011","0012"):
        raise HTTPException(503, "unavailable")
    session = conn.execute(text("""
        SELECT s.id,s.account_id FROM p032_v1.web_session s
        JOIN p032_v1.account a ON a.id=s.account_id
        WHERE s.token_digest=:token AND s.revoked_at IS NULL AND s.session_epoch=a.session_epoch
          AND s.created_at<=statement_timestamp()
          AND statement_timestamp()<least(s.idle_until,s.absolute_until)
        FOR SHARE OF a,s
    """), dict(token=sha256(token.encode("ascii")).hexdigest())).one_or_none()
    if not session:
        raise HTTPException(401, "sign in")
    if session.account_id != task.account or not lock_authorized(
            conn, task, job.recovery, read_only=True, admissions=True):
        raise hidden

    for src in sorted(brief.sources, key=lambda x: x.permit.scope):
        if current(conn, src.scope) != src.permit:
            raise hidden
    header = conn.execute(text("""
        SELECT r.set_id,r.copy_digest FROM p032_v1.retrieval r
        JOIN p032_v1.allowed_set z ON z.id=r.set_id
        JOIN p032_v1.version_ref v ON v.id=z.ceiling_ref
        JOIN p032_v1.task t ON t.id=r.task_id
        JOIN p032_v1.task_grant g ON g.id=t.grant_id AND g.ceiling_ref=v.id
        WHERE r.id=:rid AND r.task_id=:task AND r.step_id=:step AND r.attempt_id=:attempt
          AND t.status='succeeded' AND r.strategy=:strategy AND r.channel=:channel
          AND v.digest=:ceiling AND z.release_id=:release
          AND z.member_count=(SELECT count(*) FROM p032_v1.allowed_member WHERE set_id=z.id)
    """), dict(rid=rid, task=task.task, step=task.step, attempt=job.attempt, strategy=brief.strategy,
               channel=brief.query.channel, ceiling=brief.ceiling, release=brief.release)).one_or_none()
    if not header:
        raise hidden
    if brief.gateway and not conn.scalar(text("""
        SELECT EXISTS (
            SELECT 1 FROM p032_v1.candidate_handoff WHERE retrieval_id=:rid
              AND result_digest=:proof AND accepted_ref IS NOT NULL
        )
    """), dict(rid=rid, proof=header.copy_digest)):
        raise hidden
    saved = set(conn.execute(text("""
        SELECT asset_version_id,scope_id,rev FROM p032_v1.allowed_source WHERE set_id=:sid
    """), dict(sid=header.set_id)))
    if saved != {(s.scope.version, s.permit.scope, s.permit.rev) for s in brief.sources}:
        raise hidden
    items = conn.execute(text("""
        SELECT i.pos,i.chunk_id,m.asset_version_id,l.page_no,l.track_no,l.start_ms,l.end_ms
        FROM p032_v1.retrieval_item i JOIN p032_v1.allowed_member m USING(set_id,chunk_id)
        JOIN p032_v1.location l ON l.id=m.location_id
        WHERE i.retrieval_id=:rid AND i.lane='basis' ORDER BY i.pos
    """), dict(rid=rid)).mappings().all()
    basis = (*brief.query.conditions, brief.query.target)
    if ([(row.pos, row.chunk_id) for row in items] != list(enumerate(basis, 1))
            or digest((access.copy, basis)) != header.copy_digest):
        raise hidden
    if not lock_authorized(conn, task, job.recovery, read_only=True, admissions=True):
        raise hidden
    if not conn.scalar(text("""
        SELECT EXISTS (SELECT 1 FROM p032_v1.web_session WHERE id=:id
                       AND statement_timestamp()<least(idle_until,absolute_until))
           AND NOT EXISTS (
               SELECT 1 FROM p032_v1.allowed_source s JOIN p032_v1.permit_decision d USING(scope_id,rev)
               WHERE s.set_id=:sid AND d.valid_until<=statement_timestamp()
           )
    """), dict(id=session.id, sid=header.set_id)):
        raise hidden
    return dict(channel=brief.query.channel, copy=access.copy, basis=items, state="candidate")


def draft_router(access):
    router = APIRouter()

    @router.get("/api/v1/drafts/{rid}")
    def draft(rid: UUID, request: Request):
        token = request.cookies.get(COOKIE, "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            raise HTTPException(401, "sign in")
        try:
            with access.engine.begin() as conn:
                return _read(conn, access, rid, token)
        except SQLAlchemyError:
            raise HTTPException(503, "unavailable") from None

    return router
