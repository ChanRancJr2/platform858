"""Reviewer and records-manager actions bound to the current synthetic session."""

from typing import Literal
from uuid import UUID

from fastapi import Request
from pydantic import Field

from . import rights
from .desk_api import Key, Line, Revision, Strict, allow


class Stop(Strict):
    expected_revision: Revision
    binding: str = Field(pattern=r"^[0-9a-f]{64}$")
    reason: Line


class Follow(Strict):
    suspension: UUID
    delivery: UUID
    submission: UUID
    evidence: UUID | None = None


def mount(api, room, session, service):
    @api.get("/rights")
    def scope_review(request: Request):
        with session(request) as (c, actor, csrf, _):
            allow(actor.role in ("manager", "reviewer"))
            return dict(rights.listing(c, room, actor), csrf=csrf)

    @api.post("/rights/sources/{version}/stops")
    def stop(request: Request, key: Key, version: UUID, body: Stop):
        def commit(c, actor, data, _):
            allow(rights.manages(c, room, actor, version))
            return rights.stop(c, room, actor, version, data)

        return service(request, key, version, "rights.stops", body, "manager", commit)

    @api.post("/rights/works/{work}/{action}")
    def follow(
        request: Request,
        key: Key,
        work: UUID,
        action: Literal["verify", "withdraw", "receipts"],
        body: Follow,
    ):
        def commit(c, actor, data, _):
            allow(rights.can_work(c, room, actor, work))
            return rights.follow(c, room, actor, work, action, data)

        return service(request, key, work, "rights." + action, body, "reviewer", commit)
