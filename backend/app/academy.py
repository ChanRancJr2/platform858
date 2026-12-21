"""Shared controls for the opt-in synthetic class. Keep classroom and account membership separate."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import text

from . import desk, market
from .desk import fingerprint, require
from .impact import InvalidRecord
from .materials import Scope


class ReadChanged(InvalidRecord):
    """A time boundary invalidated an in-progress read. Discard its entire projection."""


ROLES = ("learner", "instructor", "moderator", "coach", "registrar", "manager")


@dataclass(frozen=True)
class Student:
    person: UUID
    name: str
    membership: UUID
    thread: UUID


@dataclass(frozen=True)
class Lesson:
    scope: Scope
    grant: UUID
    location: UUID
    file: UUID
    clip: bytes | None = field(default=None, repr=False)


@dataclass(frozen=True)
class Classroom:
    id: UUID
    exam: UUID
    students: dict[UUID, Student]
    lessons: dict[str, Lesson]
    bank: dict[str, UUID]
    practice: dict[str, tuple[UUID, ...]]


def lock(c, room, actor, write=False):
    a = room.academy
    require(a and actor.role in ROLES and actor.org == room.org and a.id in actor.assigned)
    require(c.scalar(text("SELECT version_num FROM public.platform858_revision")) == "0012")
    mode = " FOR UPDATE" if write else " FOR SHARE"
    require(
        c.scalar(
            text("SELECT id FROM scope_object WHERE id=:id AND kind='class' AND org_id=:org" + mode),
            {"id": a.id, "org": room.org},
        )
    )
    if actor.role == "learner":
        require(actor.person in a.students)
    return a


def clock(c):
    return c.scalar(text("SELECT clock_timestamp()"))


def read(c, room, ref, kind):
    r = c.execute(
        text("""SELECT v.digest,d.body FROM version_ref v JOIN desk_document d ON d.version_id=v.id
        WHERE v.org_id=:org AND v.kind=:kind AND v.id=:id
        AND v.source_group=(SELECT source_group FROM version_ref WHERE org_id=:org AND id=:plan)"""),
        {"id": ref, "kind": kind, "org": room.org, "plan": room.plan},
    ).one_or_none()
    require(r and fingerprint(r.body) == r.digest)
    return r.body


def append(c, room, actor, kind, owner, info, module="05"):
    previous = market.latest(c, room, kind, owner)
    rev = previous.revision + 1 if previous else 1
    return desk.document(c, room, owner, kind, rev, dict(info, author=str(actor.person)), module=module), rev


def membership(c, room, student):
    args = {"id": student.membership, "who": student.person, "org": room.org, "class": room.academy.id}
    require(
        c.scalar(
            text("""SELECT i.id FROM identity_scope i JOIN person p ON i.person_id=p.id
        WHERE i.id=:id AND i.person_id=:who AND i.scope_key=:class AND i.kind='member' AND p.org_id=:org
        FOR SHARE OF i"""),
            args,
        )
    )
    row = c.execute(
        text("""SELECT d.rev,d.allowed AND d.valid_from<=clock_timestamp()
          AND (d.valid_until IS NULL OR clock_timestamp()<d.valid_until) active
          FROM identity_scope i JOIN identity_decision d ON (i.id,i.current_rev)=(d.scope_id,d.rev)
          WHERE i.id=:id"""),
        args,
    ).one_or_none()
    require(row)
    return row


def enroll(c, room, actor, data):
    a = room.academy
    student = a.students.get(data["student"])
    require(student and actor.role == "registrar")
    was = membership(c, room, student)
    require(was.rev == data["expected_revision"] and was.active != data["active"])
    evidence = actor.proof(
        c,
        "class_change",
        student.membership,
        fingerprint([str(a.id), str(student.person), was.rev, data["active"], data["reason"]]),
    )
    args = {
        "id": student.membership,
        "old": was.rev,
        "new": was.rev + 1,
        "active": data["active"],
        "actor": actor.person,
        "proof": evidence,
    }
    c.execute(
        text("""INSERT INTO identity_decision VALUES(:id,:new,:old,:active,clock_timestamp(),
               NULL,:actor,:proof,clock_timestamp())"""),
        args,
    )
    require(
        c.execute(
            text("""UPDATE identity_scope SET current_rev=:new WHERE id=:id AND current_rev=:old"""), args
        ).rowcount
        == 1
    )
    return student.membership, was.rev + 1, "joined" if data["active"] else "left"


def classroom(c, room, actor):
    require(actor.role == "registrar")
    return [
        {"id": s.person, "name": s.name, "revision": m.rev, "active": m.active}
        for s in room.academy.students.values()
        for m in (membership(c, room, s),)
    ]


def paper(c, room):
    a = room.academy
    row = c.execute(text("SELECT paper_ref,rubric_ref FROM exam WHERE id=:id"), {"id": a.exam}).one_or_none()
    if not row:
        return None
    data = read(c, room, row.paper_ref, "class_paper")
    rule = read(c, room, row.rubric_ref, "class_rubric")
    require(data["class"] == str(a.id) and rule["exam"] == str(a.exam))
    return {**data, "rubric": rule, "version": row.paper_ref}


def restriction(c, room, student):
    a = room.academy
    cycle = c.execute(
        text("""SELECT x.revision,x.blocked FROM exam_control x WHERE x.exam_id=:exam
                  AND x.person_id=:p ORDER BY x.revision DESC LIMIT 1"""),
        {"exam": a.exam, "p": student.person},
    ).one_or_none()
    configured = paper(c, room)
    if not configured or str(student.person) not in configured["roster"]:
        require(not cycle)
        return "outside", 0
    require(cycle)
    if not cycle.blocked:
        return "closed", cycle.revision
    now = clock(c)
    start, due, release = (datetime.fromisoformat(configured[k]) for k in ("start", "due", "release"))
    require(start < due <= release)
    phase = "upcoming" if now < start else "exam" if now < due else "holding" if now < release else "closed"
    return phase, cycle.revision


def access(c, room, student):
    m = membership(c, room, student)
    phase, revision = restriction(c, room, student)
    return {
        "member": m.active,
        "membership": m.rev,
        "phase": phase,
        "exam_revision": revision,
        "study": m.active and phase in ("outside", "upcoming", "closed"),
    }


def assignment(c, room, actor, source, receiver, kind, subject, ref, seq=1):
    """Register a domain event and the receiver's responsibility in the business transaction."""
    key, job = uuid4(), uuid4()
    args = {
        "source": source,
        "event": key,
        "kind": kind,
        "subject": subject,
        "ref": ref,
        "receiver": receiver,
        "key": f"{subject}/{seq}",
        "id": job,
        "rev": seq,
        "who": actor.proof(
            c, "duty_source", key, fingerprint([kind, str(actor.person), str(subject), seq, str(ref)])
        ),
    }
    c.execute(
        text("""INSERT INTO domain_event VALUES
         (:source,:event,:kind,1,:kind,:subject,:rev,:rev,clock_timestamp(),clock_timestamp(),
            clock_timestamp(),:who,:event,:event,:ref)"""),
        args,
    )
    c.execute(text("INSERT INTO duty VALUES(:id,:source,:event,:receiver,:kind,:key,:ref)"), args)
    return job


def acknowledge(c, actor, duty, kind, reference):
    row = c.execute(
        text("""SELECT d.source,d.event_id,d.receiver,d.kind,d.effect_key,d.target_ref,r.receipt_ref
            FROM duty d LEFT JOIN duty_receipt r ON r.duty_id=d.id
            WHERE d.id=:id AND d.kind=:kind AND d.target_ref=:ref FOR UPDATE OF d"""),
        {"id": duty, "kind": kind, "ref": reference},
    ).one_or_none()
    require(row)
    if row.receipt_ref:
        return row.receipt_ref
    proof = actor.proof(c, "duty_done", duty, fingerprint([kind, str(actor.person), str(reference)]))
    args = dict(row._mapping, id=duty, proof=proof)
    c.execute(text("INSERT INTO receiver_event VALUES(:receiver,:source,:event_id,:proof)"), args)
    c.execute(
        text("INSERT INTO receiver_effect VALUES(:receiver,:kind,:effect_key,:target_ref,:proof)"), args
    )
    c.execute(
        text("""INSERT INTO duty_receipt VALUES(:id,:receiver,:source,:event_id,:kind,
         :effect_key,:target_ref,:proof)"""),
        args,
    )
    return proof


def denial(c, room, actor, action):
    """After rolling back a denied learner command, retain only control facts, never the input."""
    learner = room.academy.students[actor.person]
    state = access(c, room, learner)
    row = c.execute(
        text("""SELECT revision,taken FROM thread_control
        WHERE thread_id=:thread ORDER BY revision DESC LIMIT 1"""),
        {"thread": learner.thread},
    ).one()
    state.update(action=action, control=row.revision, taken=row.taken)
    ref, _ = append(c, room, actor, "class_refusal", uuid4(), state, actor.issuer)
    proof = actor.proof(c, "class_control", room.academy.id, str(ref))
    c.execute(
        text(
            """INSERT INTO audit_record VALUES(gen_random_uuid(),:who,:action,:class,:proof,clock_timestamp())"""
        ),
        {
            "who": actor.person,
            "action": "teaching.denied." + action,
            "class": room.academy.id,
            "proof": proof,
        },
    )
