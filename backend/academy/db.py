"""Database boundary shared by the four applications and the two services."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from uuid import uuid4

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection, Engine
from psycopg.types.json import Jsonb

from .settings import Settings

trace_id: ContextVar[str] = ContextVar("trace_id", default="")


def connect(settings: Settings) -> Engine:
    return create_engine(settings.db, pool_pre_ping=True, pool_size=5, max_overflow=8,
                         hide_parameters=True,
                         connect_args={"options": "-c search_path=academy,pg_catalog,public -c timezone=UTC "
                                       "-c statement_timeout=30000 -c lock_timeout=5000",
                                       "application_name": "academy858", "connect_timeout": 5})


def rows(c: Connection, statement: str, **params) -> list[dict]:
    return [dict(r) for r in c.execute(text(statement), params).mappings()]


def row(c: Connection, statement: str, **params) -> dict | None:
    record = c.execute(text(statement), params).mappings().one_or_none()
    return dict(record) if record is not None else None


def audit(c: Connection, actor: str, module: str, action: str, entity: str, **detail) -> None:
    c.execute(text("""INSERT INTO audit(actor,module,action,entity,trace,detail)
        VALUES (:a,:m,:op,:ref,:trace,:detail)"""), dict(a=actor,m=module,op=action,ref=str(entity),
        trace=trace_id.get() or uuid4().hex,detail=Jsonb(detail)))


@contextmanager
def operation(trace: str | None = None):
    token = trace_id.set(trace or uuid4().hex)
    try:
        yield trace_id.get()
    finally:
        trace_id.reset(token)
