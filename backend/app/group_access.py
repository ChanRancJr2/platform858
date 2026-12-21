"""Shared account, role, group and optional learner checks for the rehearsal API."""

from hashlib import sha256

from fastapi import HTTPException
from sqlalchemy import text


def authorize_group(conn, token, org, course, role, *, learner=None):
    conn.execute(text("SET LOCAL lock_timeout='2s'"))
    conn.execute(text("SET LOCAL statement_timeout='4s'"))
    params = dict(
        digest=sha256(token.encode("ascii")).hexdigest(), org=org, learner=learner, course=course, role=role
    )
    session = conn.execute(
        text("""
        SELECT a.person_id,a.id FROM p032_v1.web_session s
        JOIN p032_v1.account a ON a.id=s.account_id
        WHERE s.token_digest=:digest AND a.org_id=:org AND s.revoked_at IS NULL
        FOR SHARE OF s,a
    """),
        params,
    ).one_or_none()
    if not session:
        raise HTTPException(401, "sign in")
    if learner is None:
        params["learner"] = session.person_id
    params.update(actor=session.person_id, account=session.id)
    scopes = conn.execute(
        text("""
        SELECT id,kind,person_id FROM p032_v1.identity_scope
        WHERE (account_id=:account AND (kind='account' OR (kind='role' AND scope_key=:role)))
           OR (kind='member' AND scope_key=:course AND person_id IN (:actor,:learner))
        ORDER BY id FOR SHARE
    """),
        params,
    ).all()
    required = {
        ("account", session.person_id),
        ("member", learner if learner is not None else session.person_id),
    }
    if session.person_id != learner:
        required.update({("role", session.person_id), ("member", session.person_id)})
    if not required.issubset({(r.kind, r.person_id) for r in scopes}):
        raise HTTPException(404, "not visible")
    params["ids"] = [r.id for r in scopes if (r.kind, r.person_id) in required]
    if not conn.scalar(
        text("""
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
    """),
        dict(params, n=len(required)),
    ):
        raise HTTPException(404, "not visible")
    return session
