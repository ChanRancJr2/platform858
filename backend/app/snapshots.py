"""Read-only task snapshots for an explicitly injected rehearsal dataset."""

import re
from dataclasses import dataclass
from hashlib import sha256
from typing import Mapping
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import SQLAlchemyError

from .claims import AcceptedTask, lock_authorized

COOKIE = "__Host-platform858"


@dataclass(frozen=True)
class TaskAccess:
    engine: Engine
    accepted: Mapping[UUID, AcceptedTask]
    recovery: UUID


def _error(request_id, status, code, message, action):
    return JSONResponse(status_code=status, content={
        "request_id": request_id,
        "error": {"code": code, "message": message, "next_action": action},
    })


def _read(conn: Connection, access: TaskAccess, task_id: str, digest: str, request_id: str):
    sign_in = _error(request_id, 401, "SIGN_IN", "请重新登录", "sign_in")
    hidden = _error(request_id, 404, "NOT_VISIBLE", "任务不可见", "refresh")
    conn.execute(text("SET LOCAL lock_timeout = '2s'"))
    conn.execute(text("SET LOCAL statement_timeout = '4s'"))
    session = conn.execute(text("""
        SELECT s.id, a.id AS account, a.person_id, a.org_id
        FROM p032_v1.web_session s JOIN p032_v1.account a ON a.id = s.account_id
        WHERE s.token_digest = :digest AND s.revoked_at IS NULL
          AND s.session_epoch = a.session_epoch
          AND s.created_at <= statement_timestamp()
          AND statement_timestamp() < LEAST(s.idle_until, s.absolute_until)
        FOR SHARE OF a, s
    """), {"digest": digest}).one_or_none()
    if session is None:
        return sign_in
    try:
        key = UUID(task_id)
    except ValueError:
        return hidden
    task = access.accepted.get(key)
    if not task or task.task != key:
        return hidden
    if (session.account, session.person_id, session.org_id) != (task.account, task.person, task.org):
        return hidden
    if not lock_authorized(conn, task, access.recovery, read_only=True):
        return hidden

    # The original deadline may have passed while waiting on the scope or task.
    row = conn.execute(text("""
        SELECT t.id, t.status, t.revision, t.input_id, i.version_no, s.step_key,
               statement_timestamp() AS checked_at
        FROM p032_v1.task t
        JOIN p032_v1.input_version i ON i.id = t.input_id
        JOIN p032_v1.task_step s ON s.task_id = t.id
        JOIN p032_v1.web_session w ON w.id = :session
        WHERE t.id = :task AND s.id = :step
          AND statement_timestamp() < LEAST(w.idle_until, w.absolute_until)
    """), {"session": session.id, "task": key, "step": task.step}).one_or_none()
    if row is None:
        return sign_in
    return {
        "id": row.id, "revision": row.revision, "state": row.status,
        "step": row.step_key, "input_ref": {"id": row.input_id, "version": row.version_no},
        "as_of": row.checked_at, "allowed_actions": [], "request_id": request_id,
    }


def task_router(access: TaskAccess) -> APIRouter:
    router = APIRouter()

    @router.get("/api/v1/tasks/{task_id}")
    def snapshot(task_id: str, request: Request):
        request_id = request.state.request_id
        token = request.cookies.get(COOKIE, "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            return _error(request_id, 401, "SIGN_IN", "请重新登录", "sign_in")
        digest = sha256(token.encode("ascii")).hexdigest()
        try:
            with access.engine.begin() as conn:
                return _read(conn, access, task_id, digest, request_id)
        except SQLAlchemyError:
            return _error(request_id, 503, "UNAVAILABLE", "暂时无法核验访问权限", "retry")

    return router
