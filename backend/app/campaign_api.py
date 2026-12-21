"""Read-only, server-selected delivery batch. Counts are independent of financial data."""

import re
from dataclasses import dataclass
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from .group_access import authorize_group
from .snapshots import COOKIE


@dataclass(frozen=True)
class CampaignAccess:
    engine: Engine
    org: UUID
    group: UUID
    role: UUID
    plan: UUID

    def revision(self):
        try:
            with self.engine.begin() as c:
                c.execute(text("SET LOCAL statement_timeout='2s'"))
                c.execute(
                    text("""SELECT 1 FROM p032_v1.work,p032_v1.edition,p032_v1.draft_version,
                    p032_v1.submission,p032_v1.approval,p032_v1.delivery,p032_v1.delivery_confirmation,
                    p032_v1.web_session,p032_v1.account,p032_v1.identity_scope,p032_v1.identity_decision,
                    p032_v1.version_ref,p032_v1.withdrawal,p032_v1.submission_item,p032_v1.actual_use,
                    p032_v1.permit_scope,p032_v1.permit_decision LIMIT 0""")
                )
                return c.scalar(
                    text("SELECT version_num FROM public.platform858_revision WHERE version_num IN ('0008','0009','0010','0011','0012')")
                )
        except SQLAlchemyError:
            return None


def dashboard(c, access):
    rows = c.execute(
        text("""
        SELECT w.channel,w.item_no,w.revision,a.accepted,d.id delivery,
               f.id confirmed,r.delivery_id stopped,r.receipt_ref withdrawn,
               EXISTS(SELECT 1 FROM p032_v1.submission_item i
                      JOIN p032_v1.actual_use u ON u.id=i.use_id
                      JOIN p032_v1.permit_scope p ON p.id=u.scope_id
                      JOIN p032_v1.permit_decision pd ON pd.scope_id=u.scope_id AND pd.rev=u.rev
                      WHERE i.submission_id=s.id AND (p.current_rev IS DISTINCT FROM u.rev
                        OR NOT pd.is_allowed OR pd.valid_from>statement_timestamp()
                        OR pd.valid_until<=statement_timestamp())) blocked
        FROM p032_v1.work w JOIN p032_v1.version_ref v ON v.id=w.plan_ref
        LEFT JOIN p032_v1.draft_version b ON b.work_id=w.id AND b.revision=w.revision
        LEFT JOIN LATERAL (
            SELECT s.id FROM p032_v1.submission s JOIN p032_v1.edition e ON e.id=s.edition_id
            WHERE e.work_id=w.id AND e.draft_id=b.id AND e.channel=w.channel
            ORDER BY s.submitted_at DESC,s.id DESC LIMIT 1
        ) s ON true
        LEFT JOIN LATERAL (
            SELECT id,accepted FROM p032_v1.approval WHERE submission_id=s.id
            ORDER BY revision DESC LIMIT 1
        ) a ON true
        LEFT JOIN p032_v1.delivery d ON d.approval_id=a.id AND d.non_delivery_ref IS NULL
        LEFT JOIN LATERAL (
            SELECT id FROM p032_v1.delivery_confirmation WHERE delivery_id=d.id
            ORDER BY revision DESC LIMIT 1
        ) f ON true
        LEFT JOIN p032_v1.withdrawal r ON r.delivery_id=d.id
        WHERE v.org_id=:org AND w.plan_ref=:plan
        ORDER BY w.channel,w.item_no
    """),
        dict(org=access.org, plan=access.plan),
    ).all()
    items = []
    for row in rows:
        if row.withdrawn:
            status = "withdrawn"
        elif row.stopped:
            status = "withdrawal"
        elif row.blocked:
            status = "blocked"
        elif row.confirmed:
            status = "confirmed"
        elif row.delivery:
            status = "lookup"
        elif row.accepted is None:
            status = "pending"
        else:
            status = "signed" if row.accepted else "returned"
        items.append(dict(channel=row.channel, item=row.item_no, revision=row.revision, status=status))
    return dict(
        items=items,
        signed=sum(r["status"] in {"signed", "lookup", "confirmed"} for r in items),
        published=sum(r["status"] == "confirmed" for r in items),
    )


def campaign_router(access):
    router = APIRouter()

    @router.get("/api/v1/campaign/deliveries")
    def deliveries(request: Request):
        token = request.cookies.get(COOKIE, "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            raise HTTPException(401, "sign in")
        try:
            with access.engine.begin() as c:
                authorize_group(c, token, access.org, access.group, access.role)
                return dashboard(c, access)
        except SQLAlchemyError:
            raise HTTPException(503, "unavailable") from None

    return router
