"""W11 access limited to a pinned synthetic suite and separate, delegated reviewers."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import Request
from pydantic import Field

from . import evaluation
from .desk_api import Key, Line, Revision, Strict, allow
from .results import audit


class Run(Strict):
    expected_count: Revision
    epoch: Revision
    scenario: Literal["standard", "citation", "permission", "missing", "timeout"]


class Event(Strict):
    run: UUID
    epoch: Revision
    expected_revision: Revision
    reason: Line


class Case(Event):
    case: Line


class Opinion(Case):
    outcome: Literal["accept", "retain", "stop"]
    next: Line
    elapsed: Annotated[int, Field(ge=0, le=86400, strict=True)] | None
    stage: Literal["source", "retrieval", "facts", "tool", "output", "authority", "recovery"]


class Decision(Event):
    verdict: Literal["adopt", "retain", "rollback"]
    tradeoff: Line


def mount(api, room, session, service):
    suite = room.evaluation.id

    @api.get("/evaluation")
    def history(request: Request, number: int | None = None):
        with session(request) as (c, actor, csrf, _):
            allow(suite in actor.assigned and actor.role in ("maintainer", "director"))
            actor.check(c, actor.role, suite)
            board = evaluation.view(c, room, actor, number)
            audit(c, actor, "evaluation.view", suite, [number, actor.role, board["gate"]["epoch"]])
            return dict(board, csrf=csrf)

    def apply(request, key, body, action):
        role = "director" if action in ("review", "decision") else "maintainer"

        def commit(c, actor, data, _):
            return evaluation.process(c, room, actor, action, data)

        return service(request, key, suite, "evaluation." + action, body, role, commit)

    @api.post("/evaluation/runs")
    def create(request: Request, key: Key, body: Run):
        return apply(request, key, body, "runs")

    @api.post("/evaluation/review")
    def review(request: Request, key: Key, body: Opinion):
        return apply(request, key, body, "review")

    @api.post("/evaluation/decision")
    def decide(request: Request, key: Key, body: Decision):
        return apply(request, key, body, "decision")

    @api.post("/evaluation/withdraw")
    def stop(request: Request, key: Key, body: Case):
        return apply(request, key, body, "withdraw")

    @api.post("/evaluation/{action}")
    def change(request: Request, key: Key, action: Literal["pause", "repair", "resume"], body: Event):
        return apply(request, key, body, action)
