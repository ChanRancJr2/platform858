"""Private read-only impact endpoint. The caller binds one organization during rehearsal."""
from dataclasses import dataclass
from secrets import compare_digest
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from .impact import InvalidRecord, affected


@dataclass(frozen=True)
class ImpactAccess:
    engine: Engine
    org: UUID
    token: str

    def revision(self) -> str | None:
        try:
            with self.engine.begin() as conn:
                conn.execute(text("SET LOCAL statement_timeout='2s'"))
                return conn.scalar(text("""
                    SELECT version_num FROM public.platform858_revision
                    WHERE version_num IN ('0003','0004','0005','0006','0007','0008','0009','0010','0011','0012') AND NOT EXISTS (
                        SELECT 1 FROM unnest(ARRAY[
                            'suspension','permit_scope','asset_version','asset','applicability',
                            'permit_decision','evidence','actual_use','use_target',
                            'submission_item','delivery','withdrawal','edition','submission','version_ref'
                        ]) AS required(rel)
                        WHERE has_table_privilege(to_regclass('p032_v1.' || rel),'SELECT')
                              IS NOT TRUE
                    )
                """))
        except SQLAlchemyError:
            return None

    def ready(self) -> bool:
        return self.revision() is not None


def impact_router(access: ImpactAccess):
    router = APIRouter()
    if len(access.token) < 32 or not access.token.isascii():
        raise ValueError("missing rehearsal credential")

    @router.get("/api/v1/suspensions/{suspension}/impact")
    def impact(suspension: UUID, request: Request):
        auth = request.headers.get("authorization", "")
        if not auth.isascii() or not compare_digest(auth, "Bearer " + access.token):
            raise HTTPException(401, "unauthorized")
        try:
            with access.engine.begin() as conn:
                conn.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
                conn.execute(text("SET LOCAL statement_timeout='3s'"))
                return affected(conn, access.org, suspension)
        except InvalidRecord:
            raise HTTPException(404, "not found") from None
        except SQLAlchemyError:
            raise HTTPException(503, "unavailable") from None

    return router
