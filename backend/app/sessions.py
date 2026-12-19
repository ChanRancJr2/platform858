"""Session lifecycle for one synthetic principal in the disposable P04 lab."""

import hmac
import re
import secrets
from dataclasses import dataclass
from hashlib import sha256
from uuid import UUID, uuid4

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from .snapshots import COOKIE, _error

NONCE = "__Host-858-prelogin"
COOKIE_FLAGS = dict(secure=True, httponly=True, samesite="lax", path="/")
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")


@dataclass(frozen=True)
class SessionLab:
    engine: Engine
    origin: str
    account: UUID
    environment: UUID
    # A fresh random 256-bit access key per test, never a human password.
    key_digest: bytes


def _audit(conn, lab, person, session, action):
    proof = uuid4()
    values = dict(account=lab.account, person=person, env=lab.environment,
                  session=session, action=action, proof=proof, audit=uuid4(),
                  digest=sha256(f"{session}:{action}:{proof}".encode()).hexdigest())
    conn.execute(text("""
        INSERT INTO p032_v1.evidence
            (id, org_id, environment_ref, issuer, kind, object_ref, digest, recorded_at)
        SELECT :proof, org_id, :env, 'session', :action, :session, :digest, statement_timestamp()
        FROM p032_v1.account WHERE id=:account
    """), values)
    conn.execute(text("""
        INSERT INTO p032_v1.audit_record
        VALUES (:audit, :person, :action, :session, :proof, statement_timestamp())
    """), values)


def session_router(lab: SessionLab) -> APIRouter:
    router = APIRouter(prefix="/api/v1/session")
    secret = secrets.token_bytes(32)

    def csrf(nonce, cookie):
        return hmac.digest(secret, f"{nonce}.{cookie}".encode(), "sha256").hex()

    @router.get("/csrf")
    def get_csrf(request: Request):
        nonce = request.cookies.get(NONCE, "")
        if not TOKEN.fullmatch(nonce):
            nonce = secrets.token_urlsafe(32)
        response = JSONResponse({"csrf": csrf(nonce, request.cookies.get(COOKIE, ""))})
        response.set_cookie(NONCE, nonce, max_age=1800, **COOKIE_FLAGS)
        return response

    def change(request: Request, action: str):
        rid = request.state.request_id
        forbidden = _error(rid, 403, "ACTION_DENIED", "请求校验失败", "refresh")
        denied = _error(rid, 401, "SIGN_IN", "请重新登录", "sign_in")
        nonce = request.cookies.get(NONCE, "")
        old = request.cookies.get(COOKIE, "")
        submitted = request.headers.get("x-csrf-token", "")
        if (request.headers.getlist("origin") != [lab.origin]
                or request.headers.get("host") != lab.origin.split("://", 1)[1]
                or not TOKEN.fullmatch(nonce) or not submitted.isascii()
                or not hmac.compare_digest(csrf(nonce, old), submitted)):
            return forbidden

        if action == "login":
            auth = request.headers.get("authorization", "")
            if not auth.startswith("Bearer ") or not TOKEN.fullmatch(auth[7:]):
                return denied
            if not hmac.compare_digest(sha256(auth[7:].encode()).digest(), lab.key_digest):
                return denied
        elif not TOKEN.fullmatch(old):
            return denied

        values = {"account": lab.account, "digest": sha256(old.encode()).hexdigest()}
        try:
            with lab.engine.begin() as conn:
                conn.execute(text("SET LOCAL lock_timeout = '2s'"))
                conn.execute(text("SET LOCAL statement_timeout = '4s'"))
                # Session writes serialize on the account before checking the deadline.
                account = conn.execute(text("""
                    SELECT person_id, session_epoch FROM p032_v1.account
                    WHERE id=:account FOR UPDATE
                """), values).one_or_none()
                if not account:
                    return denied
                values["epoch"] = account.session_epoch
                current = conn.scalar(text("""
                    SELECT id FROM p032_v1.web_session
                    WHERE token_digest=:digest AND account_id=:account AND revoked_at IS NULL
                    FOR UPDATE
                """), values)
                if action != "logout":
                    conn.execute(text("""
                        SELECT id FROM p032_v1.identity_scope
                        WHERE account_id=:account AND kind='account' FOR SHARE
                    """), values)
                    if not conn.scalar(text("""
                        SELECT d.allowed FROM p032_v1.identity_scope s
                        JOIN p032_v1.identity_decision d ON (s.id,s.current_rev)=(d.scope_id,d.rev)
                        WHERE s.account_id=:account AND s.kind='account'
                          AND d.valid_from<=statement_timestamp()
                          AND (d.valid_until IS NULL OR d.valid_until>statement_timestamp())
                    """), values):
                        return denied

                if current and action in ("logout", "login"):
                    conn.execute(text("""
                        UPDATE p032_v1.web_session SET revoked_at=statement_timestamp() WHERE id=:id
                    """), {"id": current})
                    _audit(conn, lab, account.person_id, current, "logout")
                if action == "login":
                    token, current = secrets.token_urlsafe(32), uuid4()
                    conn.execute(text("""
                        INSERT INTO p032_v1.web_session
                        (id,account_id,token_digest,session_epoch,created_at,idle_until,absolute_until)
                        VALUES (:id,:account,:digest,:epoch,statement_timestamp(),
                                statement_timestamp()+interval '15 minutes',
                                statement_timestamp()+interval '8 hours')
                    """), dict(values, id=current, digest=sha256(token.encode()).hexdigest()))
                elif action == "renew":
                    if not current or not conn.scalar(text("""
                        UPDATE p032_v1.web_session
                        SET idle_until=LEAST(absolute_until, statement_timestamp()+interval '15 minutes')
                        WHERE id=:id AND session_epoch=:epoch AND revoked_at IS NULL
                          AND statement_timestamp()>=created_at
                          AND statement_timestamp()<LEAST(idle_until, absolute_until)
                        RETURNING id
                    """), dict(values, id=current)):
                        return denied
                if action != "logout":
                    _audit(conn, lab, account.person_id, current, action)
        except SQLAlchemyError:
            return _error(rid, 503, "UNAVAILABLE", "会话暂不可用", "retry")

        response = JSONResponse({"request_id": rid, "state": action})
        if action == "login":
            response.set_cookie(COOKIE, token, **COOKIE_FLAGS)
        if action == "logout":
            response.delete_cookie(COOKIE, **COOKIE_FLAGS)
        if action != "renew":
            response.delete_cookie(NONCE, **COOKIE_FLAGS)
        return response

    @router.post("/login")
    def login(request: Request):
        return change(request, "login")

    @router.post("/renew")
    def renew(request: Request):
        return change(request, "renew")

    @router.post("/logout")
    def logout(request: Request):
        return change(request, "logout")

    return router
