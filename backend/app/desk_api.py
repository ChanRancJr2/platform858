"""Session-bound test desk. No public, cloud, channel or payment service calls."""

import hmac
import re
import secrets
from contextlib import contextmanager
from hashlib import sha256
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from . import desk as flow
from . import workbench
from .campaign import Operator
from .group_access import authorize_group
from .impact import InvalidRecord
from .snapshots import COOKIE

Key = Annotated[UUID, Header(alias="Idempotency-Key")]
Line = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=180, pattern=r"^[^\x00]+$")
]
Revision = Annotated[int, Field(strict=True, ge=0, le=2**63 - 1)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Brief(Strict):
    slot: Line
    expected_revision: Revision
    audience: Line
    stage: Line
    question: Line
    goal: Line


class Version(Strict):
    expected_revision: Revision
    channel: Line


class Draft(Version):
    draft: UUID | None
    patch: dict[
        Literal["title", "copy", "action", "release", "subtitle"],
        Annotated[
            str,
            StringConstraints(strip_whitespace=True, min_length=1, max_length=5000, pattern=r"^[^\x00]+$"),
        ],
    ] = Field(min_length=1)


class Submit(Version):
    draft: UUID


class Edition(Version):
    submission: UUID
    edition: UUID


class Review(Edition):
    accepted: StrictBool
    position: Line
    reason: Line


class Dispatch(Edition):
    approval: UUID


class Check(Edition):
    evidence: UUID
    work: UUID


class Case(Strict):
    case: UUID


class Decision(Case):
    consultation: UUID


class Payment(Case):
    number: Line
    cents: Annotated[int, Field(strict=True, gt=0, lt=2**63)]


ROLES = {
    "briefs": "editor",
    "drafts": "editor",
    "submissions": "editor",
    "reviews": "reviewer",
    "deliveries": "reviewer",
    "checks": "reviewer",
    "consultations": "admissions",
    "enrollment": "admissions",
    "attribution": "admissions",
    "payments": "cashier",
    "verify": "cashier",
}


def allow(condition):
    if not condition:
        raise HTTPException(404, "not visible")


def by_work(desk, work):
    return next(((key, s) for key, s in desk.slots.items() if s.work == work), (None, None))


def previous(c, desk, actor, key, digest=None):
    row = (
        c.execute(
            text("""SELECT o.request_digest,r.* FROM operation o
        JOIN desk_result r ON r.operation_id=o.id
        WHERE o.org_id=:org AND o.person_id=:person AND o.key_digest=:key"""),
            {"org": actor.org, "person": actor.person, "key": key},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return None
    allow(row.plan_ref == desk.plan and ROLES.get(row.action) == actor.role)
    if row.work_id:
        _, slot = by_work(desk, row.work_id)
        allow(slot and row.work_id in actor.assigned and flow.visible(c, slot))
        allow(flow.snapshot(c, desk, slot)["state"] not in ("blocked", "new"))
    else:
        allow(row.case_id == desk.intake.case and row.case_id in actor.assigned)
    if digest and digest != row.request_digest:
        raise HTTPException(422, "key conflict")
    return {k: row[k] for k in ("operation_id", "resource_id", "action", "revision", "state")}


def record(c, desk, actor, key, digest, action, work, case, result, note):
    resource, rev, state = result
    op = uuid4()
    receipt = actor.proof(c, "operation_receipt", op, flow.fingerprint([digest, str(resource), rev, state]))
    args = {
        "op": op,
        "org": actor.org,
        "person": actor.person,
        "key": key,
        "digest": digest,
        "receipt": receipt,
        "action": action,
        "subject": work or case,
        "work": work,
        "case": case,
        "resource": resource,
        "rev": rev,
        "state": state,
        "note": note,
        "plan": desk.plan,
    }
    c.execute(text("INSERT INTO operation VALUES(:op,:org,:person,:key,:digest,:receipt)"), args)
    c.execute(
        text("""INSERT INTO audit_record VALUES
        (gen_random_uuid(),:person,:action,:subject,:receipt,clock_timestamp())"""),
        args,
    )
    c.execute(
        text("""INSERT INTO desk_result VALUES
        (:op,:plan,:work,:case,:resource,:action,:rev,:state,:note,clock_timestamp())"""),
        args,
    )
    return {"operation_id": op, "resource_id": resource, "revision": rev, "state": state, "action": action}


def router(desk: flow.Desk):
    if not re.fullmatch(r"http://127\.0\.0\.1:[0-9]{1,5}", desk.origin):
        raise ValueError("loopback origin required")
    api = APIRouter(prefix="/api/v1")
    secret = secrets.token_bytes(32)

    @contextmanager
    def session(request):
        allow("http://" + request.headers.get("host", "") == desk.origin)
        token = request.cookies.get(COOKIE, "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            raise HTTPException(401, "sign in")
        csrf = hmac.digest(secret, token.encode(), "sha256").hex()
        if request.method == "POST" and (
            request.headers.getlist("origin") != [desk.origin]
            or len(request.headers.getlist("idempotency-key")) != 1
            or not hmac.compare_digest(request.headers.get("x-csrf-token", "").encode(), csrf.encode())
        ):
            raise HTTPException(403, "request rejected")
        try:
            with desk.engine.begin() as c:
                c.execute(text("SET LOCAL search_path=p032_v1,pg_catalog,pg_temp"))
                c.execute(text("SET LOCAL statement_timeout='4s'"))
                c.execute(text("SET LOCAL lock_timeout='2s'"))
                account = c.scalar(
                    text("SELECT account_id FROM web_session WHERE token_digest=:credential"),
                    {"credential": sha256(token.encode()).hexdigest()},
                )
                if not account:
                    raise HTTPException(401, "sign in")
                allow(account in desk.assignments)
                scope, role, targets = desk.assignments[account]
                user = authorize_group(c, token, desk.org, desk.group, scope)
                allow(user.id == account)
                actor = Operator(desk.org, user.person_id, role, targets, desk.environment)
                if request.method == "POST" or request.url.path.endswith("/operations/current"):
                    c.execute(
                        text("SELECT id FROM person WHERE id=:id FOR NO KEY UPDATE"), {"id": user.person_id}
                    )
                yield c, actor, csrf, account
                # Account deadlines may have elapsed while waiting on business locks.
                authorize_group(c, token, desk.org, desk.group, scope)
        except (InvalidRecord, IntegrityError):
            raise HTTPException(409, "state changed") from None
        except SQLAlchemyError:
            raise HTTPException(503, "check original receipt") from None

    @api.get("/workbench")
    def home(request: Request):
        with session(request) as (c, actor, _, account):
            allow(actor.role in ("editor", "reviewer"))
            return workbench.read(c, desk, actor, account)

    @api.get("/workbench/media/{task}")
    def original(request: Request, task: UUID):
        with session(request) as (c, actor, _, account):
            allow(actor.role in ("editor", "reviewer"))
            record = workbench.original(c, desk, actor, account, task)
            allow(record)
            return record

    @api.get("/works")
    def listing(request: Request):
        with session(request) as (c, actor, csrf, _):
            if actor.role in ("admissions", "cashier"):
                allow(desk.intake.case in actor.assigned)
                return {
                    "role": actor.role,
                    "csrf": csrf,
                    "items": [],
                    "intake": flow.intake_state(c, desk, actor),
                }
            allow(actor.role in ("editor", "reviewer"))
            return {"role": actor.role, "csrf": csrf, "items": flow.catalog(c, desk, actor)}

    @api.get("/works/{work}/preview/{draft}")
    def preview(request: Request, work: UUID, draft: UUID):
        with session(request) as (c, actor, _, _account):
            _, slot = by_work(desk, work)
            allow(slot and actor.role in ("editor", "reviewer") and work in actor.assigned)
            row = flow.snapshot(c, desk, slot, lock=True)
            allow(row.get("draft") == draft and flow.visible(c, slot))
            release = slot.releases[row["content"]["release"]]
            allow(release.video and sha256(release.video).hexdigest() == release.digest)
            return Response(
                release.video, media_type="video/mp4", headers={"Cross-Origin-Resource-Policy": "same-origin"}
            )

    @api.get("/operations/current")
    def lookup(request: Request, key: Key):
        with session(request) as (c, actor, _, _account):
            row = previous(c, desk, actor, flow.fingerprint(str(key)))
            allow(row)
            return dict(row, replayed=True, request_id=request.state.request_id)

    def write(request, key, action, model, work=None, **extra):
        with session(request) as (c, actor, _, _account):
            allow(actor.role == ROLES[action])
            data = dict(model.model_dump(), **extra)
            case = data.get("case")
            label = data.get("slot")
            if label:
                slot = desk.slots.get(label)
                allow(slot)
                work = slot.work
            elif work:
                label, slot = by_work(desk, work)
                allow(slot)
            else:
                allow(case == desk.intake.case)
            allow((work or case) in actor.assigned)
            actor.check(c, actor.role, work or case)
            k = flow.fingerprint(str(key))
            digest = flow.fingerprint(
                [action, str(work), model.model_dump(mode="json"), {k: str(v) for k, v in extra.items()}]
            )
            item = previous(c, desk, actor, k, digest)
            replayed = item is not None
            if not replayed:
                note = data.get("number")
                if action == "reviews":
                    note = data["position"] + " · " + data["reason"]
                if work:
                    result = flow.command(c, desk, actor, slot, label, action, data)
                    flow.require(flow.visible(c, slot))
                else:
                    result = flow.receive(c, desk, actor, action, data)
                item = record(c, desk, actor, k, digest, action, work, case, result, note)
            return dict(item, replayed=replayed, request_id=request.state.request_id)

    @api.post("/briefs")
    def brief(request: Request, key: Key, body: Brief):
        return write(request, key, "briefs", body)

    @api.post("/works/{work}/drafts")
    def draft(request: Request, key: Key, work: UUID, body: Draft):
        return write(request, key, "drafts", body, work)

    @api.post("/works/{work}/submissions")
    def submit(request: Request, key: Key, work: UUID, body: Submit):
        return write(request, key, "submissions", body, work)

    @api.post("/works/{work}/reviews")
    def review(request: Request, key: Key, work: UUID, body: Review):
        return write(request, key, "reviews", body, work)

    @api.post("/works/{work}/deliveries")
    def dispatch(request: Request, response: Response, key: Key, work: UUID, body: Dispatch):
        receipt = write(request, key, "deliveries", body, work)
        response.status_code = 200 if receipt["replayed"] else 202
        return receipt

    @api.post("/deliveries/{delivery}/checks")
    def check(request: Request, key: Key, delivery: UUID, body: Check):
        return write(request, key, "checks", body, body.work, delivery=delivery)

    @api.post("/consultations")
    def consult(request: Request, key: Key, body: Case):
        return write(request, key, "consultations", body)

    @api.post("/enrollments")
    def enroll(request: Request, key: Key, body: Decision):
        return write(request, key, "enrollment", body)

    @api.post("/attributions")
    def attribute(request: Request, key: Key, body: Decision):
        return write(request, key, "attribution", body)

    @api.post("/payments")
    def register(request: Request, key: Key, body: Payment):
        return write(request, key, "payments", body)

    @api.post("/payments/{payment}/checks")
    def verify(request: Request, key: Key, payment: UUID, body: Payment):
        return write(request, key, "verify", body, payment=payment)

    return api
