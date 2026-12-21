"""HTTP boundary for the opt-in W13–W15 classroom. No provider or public channel."""

from hashlib import sha256
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Query, Request
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime, Field, StrictBool

from . import academy, exam, practice, tutoring
from . import class_material as lessons
from .desk_api import Key, Line, Revision, Strict, allow
from .impact import InvalidRecord
from .preview import mp4

Small = Annotated[int, Field(strict=True, gt=0, le=100)]
Error = Literal["plot", "overlap", "piece", "shift", "other"]


class Bound(Strict):
    target: UUID
    body: dict


class Note(Strict):
    expected_revision: Revision
    reason: Line


class Control(Note):
    reply_to: UUID | None = None


class Enrollment(Note):
    student: UUID
    active: StrictBool


class Notice(Note):
    status: Literal["delivered", "not_delivered", "unknown"]


class Stop(Note):
    code: Literal["v32-128", "recording"]


class Correction(Strict):
    version: UUID
    stop: UUID
    reason: Line


class Problem(Strict):
    topic: Literal["overlap", "shift", "other"]
    origin: StrictBool | None = None
    unit: StrictBool | None = None
    continuous: StrictBool | None = None
    a: Small | None = None
    b: Small | None = None
    t: Annotated[int, Field(strict=True, ge=-200, le=300)] | None = None
    claim: Annotated[int, Field(strict=True, ge=-1000, le=1000)] | None = None


class Member(Strict):
    membership: Revision


class Question(Member):
    control: Revision
    exam_revision: Revision
    phase: Literal["upcoming", "outside", "closed"]
    problem: Problem


class Segment(Member):
    cursor: Revision


class Selected(Strict):
    code: Line
    scale: list[Small] = Field(min_length=1, max_length=10)


class Schedule(Strict):
    students: list[UUID] = Field(min_length=1, max_length=100)
    start: AwareDatetime
    due: AwareDatetime
    release: AwareDatetime
    questions: list[Selected] = Field(min_length=1, max_length=10)


class Closure(Note):
    version: UUID


class Criterion(Strict):
    slot: Small
    point: Small


class Answer(Criterion):
    value: Line


class Paper(Member):
    version: UUID
    answers: list[Answer] = Field(min_length=1, max_length=100)


class Proposal(Strict):
    version: UUID


class Mark(Criterion):
    units: Annotated[int, Field(strict=True, ge=0, le=100)]
    error: Error | None
    reason: Line


class Grade(Note):
    receipt: UUID
    version: UUID
    marks: list[Mark] = Field(min_length=1, max_length=100)


class Change(Grade):
    appeal: UUID


class Appeal(Criterion, Member):
    receipt: UUID
    reason: Line


class Assignment(Criterion):
    student: UUID
    receipt: UUID
    sign: UUID
    error: Error
    approved: StrictBool
    questions: list[UUID] = Field(max_length=5)
    reason: Line


class Step(Member):
    expected_revision: Revision
    control: Revision


class Hint(Step):
    tier: Small


class Attempt(Step):
    kind: Literal["first", "correction"]
    value: Line


class Decision(Note):
    student: UUID
    first: Revision
    correct: StrictBool


def board(c, room, actor):
    a = academy.lock(c, room, actor)
    if actor.role == "learner":
        student = a.students[actor.person]
        guard = tutoring.stamp(c, room, student)
        data = tutoring.learn(c, room, student, guard)
        if not guard["member"]:
            return {"member": False, **data}
        if guard["study"]:
            data["practice"] = practice.view(c, room, student)
        data["paper"] = exam.paper_view(c, room, student, guard)
        if tutoring.stamp(c, room, student) != guard:
            raise academy.ReadChanged()
        return {"class_id": a.id, "name": student.name, **guard, **data}
    if actor.role == "registrar":
        return {"learners": academy.classroom(c, room, actor)}
    if actor.role == "manager":
        return lessons.staff(c, room, actor)
    if actor.role == "coach":
        students = tutoring.conversations(c, room)
        for entry in students:
            learner = a.students[entry["student"]]
            if entry["study"]:
                entry["practice"] = practice.view(c, room, learner)
        return {**lessons.staff(c, room, actor), "learners": students}
    results = exam.staff(c, room, actor)
    if actor.role == "instructor":
        results.update(lessons.staff(c, room, actor))
        for entry in results.get("learners", []):
            if entry.get("grades"):
                learner = a.students[entry["student"]]
                entry["practice"] = practice.view(c, room, learner, coach=True)
                entry["suggestions"] = (
                    practice.choices(c, room, entry["receipt"]["id"], entry["grades"][-1])
                    if (not entry.get("pending") and not entry.get("blocked") and entry["active"])
                    else []
                )
    return results


def mount(api, room, session, service):
    a = room.academy

    def allowed(actor, role):
        allow(actor.role == role and a.id in actor.assigned)

    def command(request, key, action, model, role, handler, target=None, *, sign=False):
        def apply(c, actor, values, _account):
            academy.lock(c, room, actor, True)
            body = values["body"]
            if role != "learner":
                return handler(c, room, actor, target, body) if target else handler(c, room, actor, body)
            try:
                with c.begin_nested():
                    return handler(c, room, actor, target, body)
            except InvalidRecord:
                academy.denial(c, room, actor, action)
                return JSONResponse({"detail": "state changed"}, status_code=409)

        def finish(c, actor, item, values):
            exam.finalize(c, room, actor, item, values["body"])

        payload = Bound(target=target or a.id, body=model.model_dump())
        return service(
            request, key, a.id, "teaching." + action, payload, role, apply, finalize=finish if sign else None
        )

    @api.get("/teaching")
    def info(request: Request):
        with session(request) as (c, actor, csrf, _):
            allow(actor.role in academy.ROLES and a.id in actor.assigned)
            try:
                current = board(c, room, actor)
            except academy.ReadChanged:
                # Read only. The first projection must never be sent across an exam boundary.
                current = board(c, room, actor)
            return {"role": actor.role, "csrf": csrf, "data": current}

    def eligible(c, actor, membership):
        allowed(actor, "learner")
        academy.lock(c, room, actor)
        student = a.students[actor.person]
        state = tutoring.stamp(c, room, student)
        allow(state["study"] and state["membership"] == membership)
        return student, state

    @api.get("/classes/{class_id}/history")
    def history(class_id: UUID, request: Request, membership: int = Query(gt=0)):
        with session(request) as (c, actor, _, _account):
            allow(class_id == a.id)
            student, guard = eligible(c, actor, membership)
            return tutoring.history(c, room, student, guard)

    @api.get("/classes/{class_id}/materials/{version}/{view}")
    def material(
        class_id: UUID,
        version: UUID,
        view: Literal["preview", "attachment", "page", "stream"],
        request: Request,
        membership: int = Query(gt=0),
        permit: int = Query(gt=0),
    ):
        with session(request) as (c, actor, _, _account):
            allow(class_id == a.id)
            student, guard = eligible(c, actor, membership)
            code = next((k for k, item in a.lessons.items() if item.scope.version == version), None)
            allow(code)
            p = lessons.page(c, room, code)
            allow(p and p["permit"] == permit and guard == tutoring.stamp(c, room, student))
            if view == "stream":
                clip = a.lessons[code].clip
                allow(code == lessons.VIDEO and clip and sha256(clip).hexdigest() == p["clip_digest"])
                allow(guard == tutoring.stamp(c, room, student) and lessons.page(c, room, code) == p)
                return mp4(request, clip)
            return {
                "label": p["label"],
                "body": p["attachment" if view == "attachment" else "text"],
                "view": view,
            }

    @api.post("/teaching/enrollments")
    def enroll(request: Request, key: Key, body: Enrollment):
        return command(request, key, "enroll", body, "registrar", academy.enroll)

    @api.post("/teaching/stops")
    def stop(request: Request, key: Key, body: Stop):
        return command(request, key, "stop", body, "manager", lessons.stop)

    @api.post("/teaching/replacements")
    def replace(request: Request, key: Key, body: Correction):
        return command(request, key, "replace", body, "instructor", lessons.approve)

    @api.post("/sessions/{thread}/questions", status_code=202)
    def ask(thread: UUID, request: Request, key: Key, body: Question):
        return command(request, key, "ask", body, "learner", tutoring.ask, thread)

    @api.post("/sessions/{thread}/{action}")
    def control(
        thread: UUID,
        action: Literal["takeovers", "handbacks", "notes"],
        request: Request,
        key: Key,
        body: Control,
    ):
        return command(
            request,
            key,
            action,
            body,
            "coach",
            lambda c, r, u, t, d: tutoring.teacher_action(c, r, u, t, action, d),
            thread,
        )

    @api.post("/answers/{answer}/next")
    def next_segment(answer: UUID, request: Request, key: Key, body: Segment):
        return command(request, key, "segment", body, "learner", tutoring.send, answer)

    @api.get("/answers/{answer}/segments")
    def segments(answer: UUID, request: Request, membership: int = Query(gt=0), cursor: int = Query(0, ge=0)):
        with session(request) as (c, actor, _, _account):
            student, guard = eligible(c, actor, membership)
            rows = tutoring.history(c, room, student, guard, only=answer)
            allow(rows and cursor <= rows[0]["cursor"])
            return {**rows[0], "parts": rows[0]["parts"][cursor:]}

    @api.post("/answers/{answer}/corrections")
    def correct(answer: UUID, request: Request, key: Key, body: Correction):
        return command(request, key, "correction", body, "coach", tutoring.correction, answer)

    @api.post("/answers/{answer}/receipts")
    def ack(answer: UUID, request: Request, key: Key, body: Member):
        return command(request, key, "ack", body, "learner", tutoring.confirm, answer)

    @api.post("/exams", status_code=201)
    def create(request: Request, key: Key, body: Schedule):
        return command(request, key, "schedule", body, "instructor", exam.create)

    @api.post("/exams/{test}/closures")
    def close(test: UUID, request: Request, key: Key, body: Closure):
        return command(request, key, "close", body, "instructor", exam.end, test)

    @api.post("/exam-attempts/{attempt}/submissions", status_code=201)
    def submit(attempt: UUID, request: Request, key: Key, body: Paper):
        return command(request, key, "submit", body, "learner", exam.submit, attempt)

    @api.get("/exam-attempts/{attempt}/receipt")
    def lookup(attempt: UUID, request: Request):
        with session(request) as (c, actor, _, _account):
            allowed(actor, "learner")
            academy.lock(c, room, actor)
            student = a.students[actor.person]
            now = academy.access(c, room, student)
            allow(a.exam == attempt and now["member"] and now["phase"] != "outside")
            return {
                "receipt": exam.slip(exam.received(c, room, student)),
                "accepting": now["phase"] == "exam",
            }

    @api.post("/teaching/notices/{student}")
    def notice(student: UUID, request: Request, key: Key, body: Notice):
        return command(request, key, "notice", body, "instructor", exam.check_notice, student)

    @api.post("/submissions/{receipt}/candidates")
    def proposed(receipt: UUID, request: Request, key: Key, body: Proposal):
        return command(request, key, "propose", body, "instructor", exam.candidates, receipt)

    @api.post("/submissions/{receipt}/grades")
    def grade(receipt: UUID, request: Request, key: Key, body: Grade):
        return command(request, key, "grade", body, "instructor", exam.sign, receipt, sign=True)

    @api.post("/grades/{grade}/appeals")
    def appeal(grade: UUID, request: Request, key: Key, body: Appeal):
        return command(request, key, "appeal", body, "learner", exam.appeal, grade)

    @api.post("/grades/{grade}/revisions")
    def review(grade: UUID, request: Request, key: Key, body: Change):
        return command(request, key, "revise", body, "moderator", exam.sign, grade, sign=True)

    @api.post("/remedial-assignments", status_code=201)
    def release(request: Request, key: Key, body: Assignment):
        return command(request, key, "assign", body, "instructor", practice.release)

    def step(request, key, uid, body, action):
        return command(
            request,
            key,
            action,
            body,
            "learner",
            lambda c, r, u, t, d: practice.command(c, r, u, t, action, d),
            uid,
        )

    @api.post("/practices/{item}/hints")
    def hint(item: UUID, request: Request, key: Key, body: Hint):
        return step(request, key, item, body, "hints")

    @api.post("/practices/{item}/exposures")
    def exposure(item: UUID, request: Request, key: Key, body: Step):
        return step(request, key, item, body, "exposures")

    @api.post("/practices/{item}/answers")
    def attempt(item: UUID, request: Request, key: Key, body: Attempt):
        return step(request, key, item, body, "answers")

    @api.post("/practices/{item}/decisions")
    def decision(item: UUID, request: Request, key: Key, body: Decision):
        return command(request, key, "mark", body, "instructor", practice.decide, item)
