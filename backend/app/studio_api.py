"""Session-only studio routes with an authorized local test fixture."""

from uuid import UUID

from fastapi import Request, Response
from pydantic import Field, StrictBool

from . import studio
from .desk_api import Key, Line, Revision, Strict, Submit, allow
from .preview import mp4


class Expected(Strict):
    expected_revision: Revision


class Take(Expected):
    task: UUID


class Sequence(Strict):
    sources: list[Take] = Field(min_length=1, max_length=2)


class Observation(Expected):
    attempt: UUID


class Trial(Expected):
    profile: Line
    approved: StrictBool
    reason: Line


class Returned(Expected):
    manifest: UUID
    content: str | None = Field(default=None, min_length=1, max_length=1500000)


def mount(api, room, session, service):
    @api.get("/studio")
    def studio_listing(request: Request):
        with session(request) as (c, actor, csrf, account):
            allow(actor.role == "editor")
            return dict(studio.read(c, room, actor, account), csrf=csrf)

    @api.post("/studio/sequences")
    def assemble(request: Request, key: Key, body: Sequence):
        def create(c, actor, data, account):
            return studio.assemble(c, room, actor, account, data["sources"])

        return service(request, key, room.plan, "studio.sequences", body, "editor", create)

    @api.get("/studio/sequences/{uid}/{index}")
    def playback(request: Request, uid: UUID, index: int):
        with session(request) as (c, actor, _, account):
            allow(actor.role == "editor")
            sequence = studio.sequence(c, room, actor, uid, account)
            allow(sequence and 0 <= index < len(sequence["cuts"]))
            source = room.studio.tracks[sequence["cuts"][index]["name"]]
            allow(source.clip)
            return mp4(request, source.clip)

    @api.get("/studio/tasks/{task}/frames/{second}")
    def frame(request: Request, task: UUID, second: int):
        with session(request) as (c, actor, _, account):
            source = room.studio.task(task)
            allow(
                actor.role == "editor" and source and studio.source_allowed(c, room, actor, source, account)
            )
            allow(any(s.start == second for s in source.scenes) and second in source.frames)
            return Response(
                source.frames[second],
                media_type="image/png",
                headers={"Cross-Origin-Resource-Policy": "same-origin"},
            )

    def run(request, key, subject, action, body):
        def commit(c, actor, data, account):
            if action in ("retry", "checks"):
                source = room.studio.task(subject)
                allow(source and studio.source_allowed(c, room, actor, source, account))
                return studio.process(c, room, actor, account, subject, action, data)
            if action == "trials":
                allow(subject in room.studio.recipes)
                return studio.review(c, room, actor, subject, data)
            allow(subject == room.studio.external.product)
            if action == "packages":
                return studio.package(c, room, actor, data)
            allow(action == "returns")
            return studio.receive(c, room, actor, data)

        return service(request, key, subject, "studio." + action, body, "editor", commit)

    @api.post("/studio/tasks/{task}/retry")
    def retry(request: Request, key: Key, task: UUID, body: Expected):
        return run(request, key, task, "retry", body)

    @api.post("/studio/tasks/{task}/checks")
    def query(request: Request, key: Key, task: UUID, body: Observation):
        return run(request, key, task, "checks", body)

    @api.post("/studio/recipes/{recipe}/trials")
    def trial(request: Request, key: Key, recipe: UUID, body: Trial):
        return run(request, key, recipe, "trials", body)

    @api.post("/studio/products/{product}/packages")
    def freeze(request: Request, key: Key, product: UUID, body: Submit):
        return run(request, key, product, "packages", body)

    @api.post("/studio/products/{product}/returns")
    def receive(request: Request, key: Key, product: UUID, body: Returned):
        return run(request, key, product, "returns", body)
