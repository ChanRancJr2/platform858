"""Course-bounded read model. Identity and course selection come from the server."""
import re
from dataclasses import dataclass
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from .group_access import authorize_group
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
                                        "WHERE version_num IN ('0004','0005','0006','0007','0008','0009','0010','0011','0012')"))
        except SQLAlchemyError:
            return None


def authorize(conn, access, token):
    authorize_group(conn, token, access.series.org, access.series.course, access.teacher_role,
                    learner=access.series.learner)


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
