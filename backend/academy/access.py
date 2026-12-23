"""Each request re-checks a revocable session. No raw login tokens are stored."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import secrets

from fastapi import HTTPException, Request
from sqlalchemy import text

from .db import row, audit

ACCESS = {
    "admin": ("content","admissions","data","platform","assessment","tutor"),
    "editor": ("content",),
    "advisor": ("admissions",),
    "teacher": ("assessment","tutor"),
    "student": ("tutor","assessment"),
}
COOKIE = "academy858_session"


@dataclass(frozen=True)
class User:
    id: str
    name: str
    duty: str

    def require(self, module: str, *roles: str) -> None:
        if module not in ACCESS.get(self.duty, ()) or (roles and self.duty != "admin" and self.duty not in roles):
            raise HTTPException(403,"当前身份无权执行此操作")


def digest(token: str):
    return sha256(token.encode()).hexdigest()


def issue(c, account: str) -> str:
    token=secrets.token_urlsafe(32)
    rec=row(c,"""INSERT INTO login(token_digest,account_id,generation,expires_at)
        SELECT :d,id,generation,clock_timestamp()+interval '8 hours' FROM account
        WHERE id=:a AND active RETURNING account_id""",a=account,d=digest(token))
    if not rec:
        raise HTTPException(403,"身份不可用")
    audit(c,account,"platform","login",account)
    return token


def identify(c, token: str) -> User:
    data=row(c,"""SELECT a.id,a.display_name AS name,a.duty FROM login l
              JOIN account a ON a.id=l.account_id AND l.generation=a.generation
              WHERE l.token_digest=:d AND l.expires_at>clock_timestamp() AND a.active""",d=digest(token))
    if not data:
        raise HTTPException(401,"请重新进入工作台")
    return User(**data)


def current(request: Request) -> User:
    with request.app.state.engine.connect() as c:
        return identify(c,request.cookies.get(COOKIE,""))


def end_session(c, token: str):
    c.execute(text("DELETE FROM login WHERE token_digest=:d"), {"d":digest(token)})
