"""Session-bound test desk. No public, cloud, channel or payment service calls."""

import hmac
import re
import secrets
from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from . import desk as flow
from . import academy, editorial, progress, rights, sourcing, studio, workbench
from .campaign import Operator
from .group_access import authorize_group
from .impact import InvalidRecord
from .materials import DecisionConflict, current, recheck_locked
from .preview import mp4
from .retrieval import Insufficient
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
    mode: Literal["attachments", "independent", "topic"] | None = None
    source: UUID | None = None
    action: Line | None = None
    attachments: list[UUID] | None = Field(default=None, max_length=20)


class SourceVote(Strict):
    expected_revision: Revision
    packet: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    accepted: StrictBool
    reason: Line


class Version(Strict):
    expected_revision: Revision
    channel: Line


class Supplement(Version):
    brief: UUID
    manual: Line
    attachments: list[UUID] = Field(max_length=20)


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


class Adopt(Submit):
    suggestion: UUID
    fields: list[Literal["title", "copy", "action", "subtitle"]] = Field(min_length=1, max_length=4)


class Edition(Version):
    submission: UUID
    edition: UUID


class Review(Edition):
    accepted: StrictBool
    position: Line
    reason: Line


class Dispatch(Edition):
    approval: UUID


class Redirect(Dispatch):
    target: Line
    reason: Line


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
    "supplements": "editor",
    "drafts": "editor",
    "suggestions": "editor",
    "adoptions": "editor",
    "submissions": "editor",
    "reviews": "reviewer",
    "deliveries": "reviewer",
    "redirects": "editor",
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


def core_route(path, method):
    return (path == "/api/v1/reception" or path.startswith("/api/v1/reception/")
            or (method == "GET" and path == "/api/v1/operations/current"))


def by_work(desk, work):
    return next(((key, s) for key, s in desk.slots.items() if s.work == work), (None, None))


def previous(c, desk, actor, account, key, digest=None):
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
        if not desk.sources:
            return None
        service = (
            c.execute(
                text("""SELECT r.*,o.request_digest FROM operation o JOIN service_result r ON r.operation_id=o.id
           WHERE o.org_id=:org AND o.person_id=:person AND o.key_digest=:key"""),
                {"org": actor.org, "person": actor.person, "key": key},
            )
            .mappings()
            .one_or_none()
        )
        if not service:
            return None
        if c.info.get("delivery_phase") == "core":
            allow(service.action.startswith("reception."))
        allow(
            service.plan_ref == desk.plan
            and service.duty == actor.role
            and service.subject_id in actor.assigned
        )
        if service.action in ("facts", "file"):
            p = desk.sources.get(service.subject_id)
            allow(p and p.scope.org == actor.org and current(c, p.internal()) == p.processing)
        elif service.action.startswith("results."):
            from .results import permitted

            allow(desk.market and permitted(desk, actor) and service.subject_id == desk.market.term)
            if service.action == "results.export":
                allow(desk.market.export_scope in actor.assigned)
        elif service.action.startswith("teaching."):
            allow(desk.academy and desk.academy.id == service.subject_id and actor.role in academy.ROLES)
            academy.lock(c, desk, actor)
            if actor.role == "learner":
                learner = desk.academy.students[actor.person]
                access = academy.access(c, desk, learner)
                allow(access["member"] and (access["study"] or service.action == "teaching.submit"))
        elif service.action.startswith("evaluation."):
            allow(
                desk.evaluation
                and desk.evaluation.id == service.subject_id
                and actor.role in ("maintainer", "director")
            )
        elif service.action.startswith("reception."):
            allow(desk.market and desk.market.by_case(service.subject_id)[1])
        elif service.action == "rights.stops":
            allow(rights.manages(c, desk, actor, service.subject_id))
        elif service.action in ("rights.verify", "rights.withdraw", "rights.receipts"):
            allow(rights.can_work(c, desk, actor, service.subject_id))
        else:
            allow(
                studio.receipt_allowed(
                    c, desk, actor, account, service.subject_id, service.action, service.resource_id
                )
            )
        if digest and digest != service.request_digest:
            raise HTTPException(422, "key conflict")
        return {k: service[k] for k in ("operation_id", "resource_id", "action", "revision", "state")}
    allow(c.info.get("delivery_phase") != "core")
    allow(row.plan_ref == desk.plan and ROLES.get(row.action) == actor.role)
    if row.work_id:
        _, slot = by_work(desk, row.work_id)
        allow(slot and row.work_id in actor.assigned and flow.visible(c, slot))
        allow(flow.snapshot(c, desk, slot)["state"] not in ("blocked", "new"))
        if desk.evaluation and row.action == "suggestions":
            allow(flow.editorial.suggestion_epoch(c, desk) is not None)
            if row.state == "suggested":
                offered = flow.editorial.offer(c, desk, slot, flow.snapshot(c, desk, slot))
                allow(offered and offered["id"] == row.resource_id)
        if row.action == "redirects":
            _, target = by_work(desk, row.resource_id)
            allow(target and target.work in actor.assigned and flow.visible(c, target))
        allow(recheck_locked(c, {slot.permit}))
    else:
        allow(row.case_id == desk.intake.case and row.case_id in actor.assigned)
    if digest and digest != row.request_digest:
        raise HTTPException(422, "key conflict")
    return {k: row[k] for k in ("operation_id", "resource_id", "action", "revision", "state")}


def record(c, desk, actor, key, digest, action, work, case, result, note, *, subject=None):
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
        "subject": subject or work or case,
        "duty": actor.role,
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
    if subject:
        c.execute(
            text("""INSERT INTO service_result VALUES
           (:op,:plan,:subject,:duty,:action,:resource,:rev,:state,clock_timestamp())"""),
            args,
        )
    else:
        c.execute(
            text("""INSERT INTO desk_result VALUES
            (:op,:plan,:work,:case,:resource,:action,:rev,:state,:note,clock_timestamp())"""),
            args,
        )
    return {"operation_id": op, "resource_id": resource, "revision": rev, "state": state, "action": action}


def router(desk: flow.Desk):
    address = re.fullmatch(r"https?://127\.0\.0\.1:([1-9][0-9]{0,4})", desk.origin)
    if not address or int(address[1]) > 65535:
        raise ValueError("loopback origin required")
    api = APIRouter(prefix="/api/v1")
    secret = secrets.token_bytes(32)

    @contextmanager
    def session(request):
        hosts = request.headers.getlist("host")
        allow(len(hosts) == 1 and request.scope["scheme"] + "://" + hosts[0] == desk.origin)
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
                if c.info.get("delivery_phase") == "core" and not core_route(request.url.path, request.method):
                    raise HTTPException(503, "pending verification")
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
        except Insufficient:
            # A task may lose its delegation between the first check and a fresh read.
            # Roll back the transaction and use the same opaque denial as at entry.
            raise HTTPException(404, "not visible") from None
        except (InvalidRecord, IntegrityError, DecisionConflict):
            raise HTTPException(409, "state changed") from None
        except SQLAlchemyError:
            raise HTTPException(503, "check original receipt") from None

    @api.get("/tasks/{task}/progress")
    def task_progress(request: Request, task: UUID):
        with session(request) as (c, actor, _, account):
            allow(actor.role == "editor" and task in actor.assigned)
            source = desk.studio.task(task) if desk.studio else None
            if source:
                allow(studio.source_allowed(c, desk, actor, source, account))
                state = studio.source_state(c, desk, source)
                allow(recheck_locked(c, {source.job.permit}))
                return progress.mark(task, state.revision, state.status)
            _, slot = by_work(desk, task)
            allow(slot and slot.packet and flow.visible(c, slot))
            row = flow.snapshot(c, desk, slot)
            allow(row["state"] != "blocked" and row.get("draft"))
            hint = editorial.activity(c, desk, slot, row)[0]
            allow(recheck_locked(c, {slot.permit}))
            return hint

    @api.get("/tasks/{task}/events")
    def task_events(request: Request, task: UUID):
        # Reject unauthorised connections before headers. Recheck again before every hint.
        task_progress(request, task)
        return StreamingResponse(
            progress.events(request, lambda: task_progress(request, task)),
            media_type="text/event-stream",
            headers={"X-Accel-Buffering": "no"},
        )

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
            if desk.academy and actor.role in academy.ROLES and actor.role != "manager":
                allow(desk.academy.id in actor.assigned)
                return {"role": actor.role, "csrf": csrf, "items": [], "teaching": True}
            if actor.role in ("teacher", "manager"):
                return {
                    "role": actor.role,
                    "csrf": csrf,
                    "items": [],
                    "sources": sourcing.cards(c, desk, actor),
                    "teaching": bool(
                        desk.academy and desk.academy.id in actor.assigned and actor.role == "manager"
                    ),
                    "rights": bool(desk.sources and actor.role == "manager"),
                }
            if (
                desk.evaluation
                and actor.role in ("maintainer", "director")
                and desk.evaluation.id in actor.assigned
            ):
                return {
                    "role": actor.role,
                    "csrf": csrf,
                    "items": [],
                    "evaluation": True,
                    "reception": bool(desk.market and actor.role == "director"),
                }
            if desk.market and actor.role in ("admissions", "cashier", "coordinator", "analyst", "director"):
                return {"role": actor.role, "csrf": csrf, "items": [], "reception": True}
            if actor.role in ("admissions", "cashier"):
                allow(desk.intake.case in actor.assigned)
                return {
                    "role": actor.role,
                    "csrf": csrf,
                    "items": [],
                    "intake": flow.intake_state(c, desk, actor),
                }
            allow(actor.role in ("editor", "reviewer"))
            topic = None
            if (
                desk.market
                and actor.role == "editor"
                and {desk.market.term, desk.market.course} <= actor.assigned
            ):
                from .market import latest

                selected = latest(c, desk, "topic_choice", desk.market.review)
                if selected:
                    topic = selected.body["direction"]
            return {
                "topic": topic,
                "role": actor.role,
                "csrf": csrf,
                "items": flow.catalog(c, desk, actor),
                "studio": bool(desk.studio and actor.role == "editor"),
                "results": bool(
                    desk.market
                    and actor.role == "editor"
                    and desk.market.term in actor.assigned
                    and desk.market.course in actor.assigned
                ),
                "rights": bool(desk.sources and actor.role == "reviewer"),
            }

    @api.get("/works/{work}/preview/{draft}")
    def preview(request: Request, work: UUID, draft: UUID):
        with session(request) as (c, actor, _, _account):
            _, slot = by_work(desk, work)
            allow(slot and actor.role in ("editor", "reviewer") and work in actor.assigned)
            row = flow.snapshot(c, desk, slot, lock=True)
            allow(row.get("draft") == draft and flow.visible(c, slot))
            release = slot.releases[row["content"]["release"]]
            allow(release.video and sha256(release.video).hexdigest() == release.digest)
            video = mp4(request, release.video)
            allow(recheck_locked(c, {slot.permit}))
            return video

    @api.get("/works/{work}/suggestions/{suggestion}")
    def suggestion(request: Request, work: UUID, suggestion: UUID):
        with session(request) as (c, actor, _, _account):
            _, slot = by_work(desk, work)
            allow(slot and slot.packet and actor.role == "editor" and work in actor.assigned)
            row = flow.snapshot(c, desk, slot, lock=True)
            allow(row.get("draft") and flow.visible(c, slot))
            item = flow.editorial.offer(c, desk, slot, row)
            allow(item and item["id"] == suggestion and recheck_locked(c, {slot.permit}))
            return item

    @api.get("/operations/current")
    def lookup(request: Request, key: Key):
        with session(request) as (c, actor, _, _account):
            row = previous(c, desk, actor, _account, flow.fingerprint(str(key)))
            allow(row)
            return dict(row, replayed=True, request_id=request.state.request_id)

    def write(request, key, action, model, work=None, **extra):
        with session(request) as (c, actor, _, account):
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
                allow(not desk.market and case == desk.intake.case)
            allow((work or case) in actor.assigned)
            actor.check(c, actor.role, work or case)
            k = flow.fingerprint(str(key))
            digest = flow.fingerprint(
                [action, str(work), model.model_dump(mode="json"), {k: str(v) for k, v in extra.items()}]
            )
            item = previous(c, desk, actor, account, k, digest)
            replayed = item is not None
            if not replayed:
                note = data.get("number")
                if action == "redirects":
                    note = data["target"] + " · " + data["reason"]
                if action == "reviews":
                    note = data["position"] + " · " + data["reason"]
                if work:
                    result = flow.command(c, desk, actor, slot, label, action, data)
                    flow.require(flow.visible(c, slot))
                else:
                    result = flow.receive(c, desk, actor, action, data)
                item = record(c, desk, actor, k, digest, action, work, case, result, note)
                if work:
                    flow.require(recheck_locked(c, {slot.permit}))
            return dict(item, replayed=replayed, request_id=request.state.request_id)

    def service(request, key, subject, action, model, role, callback, *, finalize=None):
        with session(request) as (c, actor, _, account):
            allow(actor.role == role and subject in actor.assigned)
            if action.startswith("teaching."):
                module = (
                    "05"
                    if role in ("instructor", "moderator") or action in ("teaching.submit", "teaching.appeal")
                    else ("03" if role in ("manager", "registrar") else "06")
                )
                actor = replace(actor, issuer=module)
            actor.check(c, role, subject)
            k = flow.fingerprint(str(key))
            digest = flow.fingerprint([action, str(subject), model.model_dump(mode="json")])
            item = previous(c, desk, actor, account, k, digest)
            replayed = item is not None
            if not replayed:
                result = callback(c, actor, model.model_dump(), account)
                if isinstance(result, Response):
                    return result
                item = record(c, desk, actor, k, digest, action, None, None, result, None, subject=subject)
                if finalize:
                    finalize(c, actor, item, model.model_dump())
            return dict(item, replayed=replayed, request_id=request.state.request_id)

    if desk.academy:
        from .teaching_api import mount as mount_teaching

        mount_teaching(api, desk, session, service)

    if desk.evaluation:
        from .evaluation_api import mount as mount_evaluation

        mount_evaluation(api, desk, session, service)

    if desk.market:
        from .market_api import mount as mount_market
        from .results_api import mount as mount_results

        mount_market(api, desk, session, service)
        mount_results(api, desk, session, service)

    if desk.sources:
        from .rights_api import mount as mount_rights

        mount_rights(api, desk, session, service)

    if desk.studio:
        from .studio_api import mount

        mount(api, desk, session, service)

    @api.post("/sources/{version}/{lane}")
    def source_review(
        request: Request, key: Key, version: UUID, lane: Literal["facts", "file"], body: SourceVote
    ):
        def apply(c, actor, data, _account):
            packet = desk.sources.get(version)
            allow(packet)
            return sourcing.vote(c, desk, actor, packet, lane, data)

        return service(request, key, version, lane, body, "teacher" if lane == "facts" else "manager", apply)

    @api.post("/works/{work}/supplements")
    def supplement(request: Request, key: Key, work: UUID, body: Supplement):
        return write(request, key, "supplements", body, work)

    @api.post("/briefs")
    def brief(request: Request, key: Key, body: Brief):
        return write(request, key, "briefs", body)

    @api.post("/works/{work}/suggestions")
    def suggest(request: Request, key: Key, work: UUID, body: Submit):
        return write(request, key, "suggestions", body, work)

    @api.post("/works/{work}/adoptions")
    def adopt(request: Request, key: Key, work: UUID, body: Adopt):
        return write(request, key, "adoptions", body, work)

    @api.post("/works/{work}/drafts")
    def draft(request: Request, key: Key, work: UUID, body: Draft):
        return write(request, key, "drafts", body, work)

    @api.post("/works/{work}/submissions")
    def submit(request: Request, key: Key, work: UUID, body: Submit):
        return write(request, key, "submissions", body, work)

    @api.post("/works/{work}/reviews")
    def review(request: Request, key: Key, work: UUID, body: Review):
        return write(request, key, "reviews", body, work)

    @api.post("/works/{work}/redirects")
    def redirect(request: Request, key: Key, work: UUID, body: Redirect):
        return write(request, key, "redirects", body, work)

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
