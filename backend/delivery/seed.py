"""Synthetic P08 inputs for the optional deployment exercise. Run on the Windows host only."""

from __future__ import annotations

import os
import re
import secrets
import sys
from dataclasses import dataclass, field
from hashlib import sha256
from uuid import uuid4

from sqlalchemy import text

from app import bundle
from .build import LOCAL, ROOT
from .stack import ensure

# Reuse the reviewed scenario generators, not a copy of a developer's test database.
sys.path.insert(0, str(ROOT / "backend/tests"))
import call_lab
import desk_lab
import evaluation_lab
import material_lab
import postgres_lab
import reception_lab
import retrieval_lab
import sourcing_lab
import studio_lab
import teaching_seed
import vector_lab

from app import gateway


@dataclass
class Scene:
    raw: bytes = field(repr=False)
    accounts: dict = field(repr=False)
    tokens: dict = field(repr=False)
    blobs: dict = field(repr=False)
    desk: object = field(repr=False)


def enqueue(stack, sample=None):
    task, values, _ = sample or postgres_lab.seed_claim(stack.engine)
    with stack.engine.begin() as c:
        stack.verify_owner(c)
        c.execute(text("INSERT INTO rehearsal.probe VALUES(:id,:batch,:acceptance)"),
                  dict(id=task.task, batch=values["recovery"], acceptance=bundle.encode(task)))
    return task.task


def seed(stack, *, course=None):
    engine = stack.engine
    if course:
        ensure(re.fullmatch(r"p07-[a-z0-9-]+", course), "invalid course group")
        os.environ["APP858_COURSE_RUN"] = course
    else:
        os.environ.pop("APP858_COURSE_RUN", None)
    with engine.begin() as c:
        stack.verify_owner(c)
        ensure(not c.scalar(text("SELECT count(*) FROM p032_v1.person")), "refuse to reseed an existing site")
    sample = postgres_lab.seed_claim(engine)
    asset = material_lab.seed_file(engine, sample)
    initial = desk_lab.seed_desk(engine, sample, asset, batch=True)
    with engine.begin() as c:
        room, tokens, d = sourcing_lab.prepare(c, *initial)
        room = studio_lab.configure(c, room, d, sample[0])
        room, tokens, d = reception_lab.configure(c, room, tokens, d)
        room, tokens, d = evaluation_lab.configure(c, room, tokens, d)
        room, tokens, d = teaching_seed.configure(c, room, tokens, d, shared_lecture=False)
        accounts = {}
        for role, token in tokens.items():
            account = c.scalar(text("SELECT account_id FROM p032_v1.web_session WHERE token_digest=:h"),
                               dict(h=sha256(token.encode()).hexdigest()))
            ensure(account in room.assignments, "unknown registered account")
            accounts[role] = account
    required = set()
    raw = bundle.encode(room, media=required)
    blobs = {}
    if course:
        for f in (LOCAL / course).iterdir():
            if f.suffix in {".png", ".mp4"} and f.stat().st_size <= 4_000_000:
                payload = f.read_bytes()
                digest = sha256(payload).hexdigest()
                if digest in required:
                    blobs[digest] = payload
    ensure(set(blobs) == required and bool(required) == bool(course), "unregistered media")
    ensure(bundle.decode(raw, blobs, engine=engine) == room, "descriptor changed")
    ensure(all(value.encode() not in raw for value in tokens.values()), "session escaped into descriptor")
    stack.bind(raw)
    enqueue(stack, sample)
    return Scene(raw, accounts, tokens, blobs, room)


def fresh_sessions(stack, accounts):
    tokens = {role: secrets.token_urlsafe(32) for role in accounts}
    with stack.engine.begin() as c:
        stack.verify_owner(c)
        ensure(c.scalar(text("SELECT phase FROM rehearsal.gate")) == "locked", "rotate while locked")
        c.execute(text("UPDATE p032_v1.web_session SET revoked_at=clock_timestamp() WHERE revoked_at IS NULL"))
        for name, account in accounts.items():
            result = c.execute(text("""INSERT INTO p032_v1.web_session
              SELECT gen_random_uuid(),id,:digest,session_epoch,now(),now()+interval '30 minutes',
                     now()+interval '1 hour',NULL
              FROM p032_v1.account WHERE id=:id"""),
              dict(digest=sha256(tokens[name].encode()).hexdigest(), id=account))
            ensure(result.rowcount == 1, "lost account during restore")
    return tokens


def prepare_call(stack):
    """Offline gateway only. Prepare an independently indexed, synthetic input."""
    db = stack.engine
    sample = postgres_lab.seed_claim(db)
    asset = material_lab.seed_file(db, sample)
    inputs = retrieval_lab.seed_input(db, asset, sample)
    indexed = vector_lab.seed_index(db, inputs, gateway=True)
    return call_lab.setup(db, db, indexed), indexed


def unknown_call(stack, *, started, prepared=None):
    db = stack.engine
    request, indexed = prepared or prepare_call(stack)
    ticket = gateway.reserve(db, request, uuid4())
    ensure(ticket and gateway.advance(db, request, ticket, "sent"), "simulated send failed")
    if started:
        ensure(gateway.advance(db, request, ticket, "accepted"), "simulated acceptance failed")
        ensure(gateway.advance(db, request, ticket, "started"), "simulated start failed")
    ensure(gateway.timeout(db, ticket.call), "could not hold unknown")
    ensure(gateway.inspect_call(db, ticket.call)["state"] == "unknown", "unknown not retained")
    return request, ticket, indexed
