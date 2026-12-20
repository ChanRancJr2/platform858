"""Course-bounded read model. Identity and course selection come from the server."""
import re
from dataclasses import dataclass
from hashlib import sha256
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from .reports import PublicationConflict, Series, report
from .snapshots import COOKIE


@dataclass(frozen=True)
class LearningAccess:
    engine: Engine
    series: Series
    student_key: str
    teacher_role: UUID

    def ready(self):
        return self.revision() is not None

    def revision(self):
        try:
            with self.engine.begin() as conn:
                conn.execute(text("SET LOCAL statement_timeout='2s'"))
                conn.execute(text("""
                    SELECT 1 FROM p032_v1.web_session, p032_v1.account, p032_v1.identity_scope,
                        p032_v1.identity_decision, p032_v1.report_snapshot, p032_v1.report_series,
                        p032_v1.version_ref, p032_v1.learning_batch LIMIT 0
                """))
                return conn.scalar(text("SELECT version_num FROM public.platform858_revision "
                                        "WHERE version_num IN ('0004','0005','0006','0007')"))
        except SQLAlchemyError:
            return None


def authorize(conn, access, token):
    conn.execute(text("SET LOCAL lock_timeout='2s'"))
    conn.execute(text("SET LOCAL statement_timeout='4s'"))
    params = dict(digest=sha256(token.encode("ascii")).hexdigest(), org=access.series.org,
                  learner=access.series.learner, course=access.series.course, role=access.teacher_role)
    session = conn.execute(text("""
        SELECT a.person_id,a.id FROM p032_v1.web_session s
        JOIN p032_v1.account a ON a.id=s.account_id
        WHERE s.token_digest=:digest AND a.org_id=:org AND s.revoked_at IS NULL
        FOR SHARE OF s,a
    """), params).one_or_none()
    if not session:
        raise HTTPException(401, "sign in")
    params.update(actor=session.person_id, account=session.id)
    scopes = conn.execute(text("""
        SELECT id,kind,person_id FROM p032_v1.identity_scope
        WHERE (account_id=:account AND (kind='account' OR (kind='role' AND scope_key=:role)))
           OR (kind='member' AND scope_key=:course AND person_id IN (:actor,:learner))
        ORDER BY id FOR SHARE
    """), params).all()
    required = {("account", session.person_id), ("member", access.series.learner)}
    if session.person_id != access.series.learner:
        required.update({("role", session.person_id), ("member", session.person_id)})
    if not required.issubset({(r.kind, r.person_id) for r in scopes}):
        raise HTTPException(404, "not visible")
    params["ids"] = [r.id for r in scopes if (r.kind, r.person_id) in required]
    if not conn.scalar(text("""
        SELECT EXISTS (
            SELECT 1 FROM p032_v1.web_session s JOIN p032_v1.account a ON a.id=s.account_id
            WHERE s.token_digest=:digest AND a.id=:account AND s.session_epoch=a.session_epoch
              AND s.revoked_at IS NULL AND s.created_at<=statement_timestamp()
              AND statement_timestamp()<least(s.idle_until,s.absolute_until)
        ) AND (
            SELECT count(*) FROM p032_v1.identity_scope i JOIN p032_v1.identity_decision d
              ON (i.id,i.current_rev)=(d.scope_id,d.rev)
            WHERE i.id=ANY(:ids) AND d.allowed AND d.valid_from<=statement_timestamp()
              AND (d.valid_until IS NULL OR statement_timestamp()<d.valid_until)
        ) = :n
    """), dict(params, n=len(required))):
        raise HTTPException(404, "not visible")


def learning_router(access: LearningAccess):
    router = APIRouter()

    @router.get("/api/v1/learning/{student}/skills/{skill}")
    def skill_report(student: str, skill: str, request: Request, window: str = "30d",
                     revision: int | None = Query(default=None, ge=1, le=2**63-1)):
        token = request.cookies.get(COOKIE, "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            raise HTTPException(401, "sign in")
        if (student, skill, window) != (access.student_key, access.series.skill, "30d"):
            raise HTTPException(404, "not visible")
        try:
            with access.engine.begin() as conn:
                authorize(conn, access, token)
                result = report(conn, access.series, revision)
                if not result and revision is not None:
                    raise HTTPException(404, "not found")
                return result or {"status": "pending"}
        except (SQLAlchemyError, PublicationConflict):
            raise HTTPException(503, "unavailable") from None

    return router
