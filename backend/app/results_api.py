"""Authorized summary contracts. Neither individual evidence nor arbitrary filters are exposed."""

from typing import Literal
from uuid import UUID

from fastapi import Request, Response

from . import results, retrospective
from .desk_api import Key, Line, Revision, Strict, allow


class Version(Strict):
    expected_revision: Revision


class Export(Version):
    purpose: Literal["reconcile"]
    scope: Literal["channel_summary"]


class Proposal(Version):
    idea_revision: Revision


class Idea(Proposal):
    audience: Line
    hypothesis: Line
    variable: Line


class Direction(Proposal):
    direction: Line


def mount(api, room, session, service):
    def authorize(actor, export=False):
        allow(results.permitted(room, actor))
        if export:
            allow(actor.role == "analyst" and room.market.export_scope in actor.assigned)

    @api.get("/results")
    def read(request: Request):
        with session(request) as (c, actor, csrf, _):
            authorize(actor)
            return dict(results.read(c, room, actor), csrf=csrf)

    @api.get("/results/exports/{handle}")
    def download(request: Request, handle: UUID):
        with session(request) as (c, actor, _, _):
            authorize(actor, True)
            data = results.download(c, room, actor, handle)
            allow(data)
            return Response(
                data,
                media_type="text/csv",
                headers={
                    "Cache-Control": "private, no-store",
                    "Content-Disposition": 'attachment; filename="MKT-01-channels.csv"',
                },
            )

    def run(request, key, body, role, action):
        def change(c, actor, data, account):
            authorize(actor, action == "export")
            if action == "snapshots":
                return results.freeze(c, room, actor, data, account)
            if action == "export":
                return results.prepare(c, room, actor, data, account)
            return retrospective.act(c, room, actor, action, data)

        return service(request, key, room.market.term, "results." + action, body, role, change)

    @api.post("/results/snapshots")
    def freeze(request: Request, key: Key, body: Version):
        return run(request, key, body, "analyst", "snapshots")

    @api.post("/results/exports")
    def export(request: Request, key: Key, body: Export):
        return run(request, key, body, "analyst", "export")

    @api.post("/results/review/advance")
    def advance(request: Request, key: Key, body: Version):
        return run(request, key, body, "analyst", "advance")

    @api.post("/results/review/idea")
    def idea(request: Request, key: Key, body: Idea):
        return run(request, key, body, "editor", "idea")

    @api.post("/results/review/submit")
    def submit(request: Request, key: Key, body: Proposal):
        return run(request, key, body, "editor", "submit")

    @api.post("/results/review/choose")
    def choose(request: Request, key: Key, body: Direction):
        return run(request, key, body, "director", "choose")
