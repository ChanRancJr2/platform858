"""HTTP contracts for the isolated W07 and W08 desks."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import Request
from pydantic import Field

from . import market
from .desk_api import Key, Line, Revision, Strict, allow


class Note(Strict):
    expected_revision: Revision
    reason: Line


class Link(Note):
    contact: UUID


class Accept(Note):
    offer: UUID


class Source(Note):
    source: Line
    basis: Literal["sequence", "channel", "work"]


class Ruling(Note):
    proposal: UUID


class Cash(Strict):
    number: Annotated[str, Field(pattern="^[A-Z0-9]{1,64}$")]
    cents: Annotated[int, Field(strict=True, gt=0, lt=2**63)]


class Dispute(Strict):
    conflict: UUID
    reason: Line


def mount(api, room, session, service):
    @api.get("/reception")
    def listing(request: Request):
        with session(request) as (c, actor, csrf, _):
            allow(actor.role in ("admissions", "coordinator", "cashier"))
            return dict(market.read(c, room, actor), csrf=csrf)

    def act(request, key, case, action, body):
        role = (
            "cashier"
            if action in ("post", "resolve-conflict")
            else "coordinator"
            if action == "reassign"
            else "admissions"
        )

        def commit(c, actor, data, account):
            allow(room.market.by_case(case)[1])
            if action == "links":
                return market.identify(c, room, actor, case, data)
            if role == "cashier":
                return market.settle(c, room, actor, case, action, data)
            if action in ("consult", "offer", "accept", "note", "reassign"):
                return market.consult(c, room, actor, case, action, data, account)
            return market.choose(c, room, actor, case, action, data, account)

        return service(request, key, case, "reception." + action, body, role, commit)

    @api.post("/reception/{case}/links")
    def identify(request: Request, key: Key, case: UUID, body: Link):
        return act(request, key, case, "links", body)

    @api.post("/reception/{case}/accept")
    def accept(request: Request, key: Key, case: UUID, body: Accept):
        return act(request, key, case, "accept", body)

    @api.post("/reception/{case}/approve")
    def approve(request: Request, key: Key, case: UUID, body: Ruling):
        return act(request, key, case, "approve", body)

    @api.post("/reception/{case}/post")
    def post(request: Request, key: Key, case: UUID, body: Cash):
        return act(request, key, case, "post", body)

    @api.post("/reception/{case}/resolve-conflict")
    def retain(request: Request, key: Key, case: UUID, body: Dispute):
        return act(request, key, case, "resolve-conflict", body)

    @api.post("/reception/{case}/sources/{action}")
    def select(request: Request, key: Key, case: UUID, action: Literal["resolve", "propose"], body: Source):
        return act(request, key, case, action, body)

    @api.post("/reception/{case}/{action}")
    def follow(
        request: Request,
        key: Key,
        case: UUID,
        action: Literal["consult", "enroll", "attribute", "note", "offer", "reassign"],
        body: Note,
    ):
        return act(request, key, case, action, body)
