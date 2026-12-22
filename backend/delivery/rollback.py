"""Optional offline compatibility check against one previously verified, locally retained executable."""

from time import monotonic
from uuid import uuid4

from sqlalchemy import text

from app import gateway
from . import docker, faults, image, reconcile as rec, scenarios as flow, seed
from .stack import CHECKPOINT, REVISION, ensure

# This old build lacked core-only receipt lookup. Never use it for a recovered service.
PREVIOUS = "fe3659d836a61f4b3abef16073c7dd2c4f42e721859551414d3b07eac269f915"
IMAGE_ID = "sha256:b4d3019701ea457ce2d8665796ec67896af5f1bc9196ebcabb4c7bc345945755"


def eligible(purpose, phase, revision, checkpoint, current, other):
    return (purpose == "test" and phase == "locked" and revision == REVISION and
            checkpoint == CHECKPOINT and current != other)


def change(stack, release, known_image):
    tag = image.reference(release)
    ensure(image.verify(tag, release, image.inspect_base()) == known_image, "unknown previous image")
    stack.revision()
    for role in ("worker", "api"):
        stack.stop_process(role)
        ensure(docker.call("inspect", "--format", "{{.State.Running}}", stack.ids[role]) == "false",
               "old process still running")
    generation = uuid4().hex
    with stack.engine.begin() as c:
        stack.verify_owner(c)
        gate = c.execute(text("SELECT * FROM rehearsal.gate FOR UPDATE")).one()
        revision = c.scalar(text("SELECT version_num FROM public.platform858_revision"))
        ensure(eligible(stack.purpose, gate.phase, revision, gate.checkpoint, gate.release, release)
               and gate.generation == stack.generation and gate.release == stack.release,
               "rollback blocked by incompatibility")
        c.execute(text("UPDATE rehearsal.gate SET release=:release,generation=:generation"),
                  dict(release=release, generation=generation))
        c.execute(text("UPDATE rehearsal.pulse SET seen=NULL,ticks=0"))
    stack.generation, stack.release, stack.tag, stack.image_id = generation, release, tag, known_image


def business(stack):
    state = rec.snapshot(stack)
    state.pop("web_session")
    return rec.summary(state)


def roundtrip(stack, scene, cert):
    ensure(stack.purpose == "test", "test installation required")
    if not docker.call("image", "ls", "-q", image.reference(PREVIOUS)):
        return {"status": "not_run", "reason": "previous_local_image_missing"}
    release, current = stack.release, stack.image_id
    _, ticket, _ = seed.unknown_call(stack, started=True)
    before = business(stack)
    checkpoints = []
    for other, identity in [(PREVIOUS, IMAGE_ID), (release, current)]:
        started = monotonic()
        change(stack, other, identity)
        old = scene.tokens
        scene.tokens = seed.fresh_sessions(stack, scene.accounts)
        stack.boot("worker")
        with flow.start(stack, scene, cert) as c:
            faults.heartbeat(stack)
            b = flow.Browser(c, scene.tokens)
            ensure(flow.Browser(c, old).get("editor").status_code in (401, 404), "old login remains valid")
            ensure(flow.market.item(b, "M01")["net"] == 198000 and b.read()["state"] == "confirmed"
                   and b.read(slot="DY-A")["state"] == "draft", "manual work lost")
            ensure(gateway.recovery_plan(stack.engine, ticket.call)["action"] == "check_original",
                   "unresolved operation changed")
            stack.phase("active", "locked")
            ensure(business(stack) == before, "version change modified business data")
            checkpoints.append(dict(release=other, seconds=round(monotonic() - started, 3)))
    return dict(status="verified", switches=checkpoints, business=before)
