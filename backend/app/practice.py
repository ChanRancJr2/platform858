"""Per-learner reviewed practice, exposure evidence and replay of the first answer."""

from uuid import uuid4

from sqlalchemy import text

from . import academy, exam, learning, market, tutoring
from .desk import require

SKILL = "连续矩形卷积"


def question(c, room, uid, error):
    require(uid in room.academy.practice.get(error, ()))
    body = academy.read(c, room, uid, "practice_question")
    require(body["reviewed"] and body["error"] == error and body["class"] == str(room.academy.id))
    return body


def rounds(c, room, rid):
    return market.records(c, room, "practice_choice", rid)


def key(point):
    return point["slot"], point["point"], point["error"]


def choices(c, room, rid, grade):
    history = rounds(c, room, rid)
    available = []
    for point in grade["points"]:
        error = point["error"]
        if not error:
            continue
        existing = [r for r in history if key(r.body) == key(point)]
        if any(r.body["approved"] or r.body["sign"] == str(grade["id"]) for r in existing):
            continue
        options = [
            {"id": q, "text": question(c, room, q, error)["text"]} for q in room.academy.practice[error]
        ]
        available.append({"slot": point["slot"], "point": point["point"], "error": error, "choices": options})
    return available


def reconcile(c, room, actor, rid, job, ref, revision):
    """A changed grade refreshes the recommendation. No background resend."""
    grades = exam.signed(c, room, rid)
    require(len(grades) == revision)
    changed = [
        {"slot": p["slot"], "point": p["point"], "before": old["error"], "after": p["error"]}
        for old, p in zip(grades[-2]["points"], grades[-1]["points"], strict=True)
        if old["decision"] != p["decision"]
    ]
    require(len(changed) == 1)
    academy.append(
        c,
        room,
        actor,
        "practice_review",
        rid,
        {"changed": changed, "revision": revision, "sign": str(grades[-1]["id"])},
        "06",
    )
    academy.acknowledge(c, actor, job, "review_practice", ref)


def release(c, room, actor, data):
    row = exam.verified_submission(c, room, data["receipt"])
    student = room.academy.students[row.person_id]
    guard = academy.access(c, room, student)
    require(
        actor.role == "instructor"
        and student.person == data["student"]
        and guard["study"]
        and exam.basis(c, room, academy.paper(c, room))
        and not exam.pending(c, room, row.id)
    )
    grade = exam.latest_sign(c, row.id)
    require(grade and grade.id == data["sign"])
    plan = next(
        (
            item
            for item in choices(c, room, row.id, exam.signed(c, room, row.id)[-1])
            if key(item) == key(data)
        ),
        None,
    )
    require(plan)
    selected = data["questions"]
    require(
        len(selected) == len(set(selected))
        and bool(selected) == data["approved"]
        and set(selected) <= {q["id"] for q in plan["choices"]}
    )
    group = uuid4()
    body = {
        "round": str(group),
        "sign": str(grade.id),
        "slot": data["slot"],
        "point": data["point"],
        "student": str(student.person),
        "error": data["error"],
        "approved": data["approved"],
        "reason": data["reason"],
        "questions": [str(i) for i in selected],
        "membership": guard["membership"],
    }
    ref, rev = academy.append(c, room, actor, "practice_choice", row.id, body, "06")
    if not selected:
        return ref, rev, "declined"
    proof = actor.proof(c, "practice_release", group, str(ref))
    for index, q in enumerate(selected, 1):
        c.execute(
            text("""INSERT INTO practice_item
            VALUES(:id,:person,:group_id,:slot,:question,:sign,:proof,clock_timestamp(),clock_timestamp(),:rid)"""),
            {
                "id": uuid4(),
                "person": student.person,
                "group_id": group,
                "slot": index,
                "question": q,
                "sign": grade.id,
                "proof": proof,
                "rid": row.id,
            },
        )
    academy.assignment(c, room, actor, "06", "learner", "practice_release", group, ref)
    require(academy.access(c, room, student) == guard)
    return group, rev, "assigned"


def details(c, room, student):
    result = []
    row = exam.received(c, room, student)
    if not row:
        return result
    grades = exam.signed(c, room, row.id)
    if not grades:
        return result
    now = academy.access(c, room, student)
    # A withdrawn exercise cannot reappear just because an old error label recurs later.
    active_by_sign = {}
    retained = None
    for grade in reversed(grades):
        current = {key(p) for p in grade["points"] if p["error"]}
        retained = current if retained is None else retained & current
        active_by_sign[grade["id"]] = retained
    hold = exam.pending(c, room, row.id) is not None
    history = {r.body["round"]: r for r in rounds(c, room, row.id) if r.body["approved"]}
    for item in c.execute(
        text("""SELECT p.id,p.round_id,p.question_ref,p.sign_id,p.slot,
        d.id duty,d.target_ref,r.receipt_ref FROM practice_item p
        JOIN duty d ON d.kind='practice_release' AND d.effect_key=p.round_id::text||'/1'
        LEFT JOIN duty_receipt r ON r.duty_id=d.id
        WHERE p.receipt_id=:id AND p.person_id=:who ORDER BY p.assigned_at,p.slot"""),
        {"id": row.id, "who": student.person},
    ):
        choice = history.get(str(item.round_id))
        require(
            choice
            and choice.id == item.target_ref
            and choice.body["sign"] == str(item.sign_id)
            and choice.body["questions"][item.slot - 1] == str(item.question_ref)
        )
        valid = (
            not hold
            and key(choice.body) in active_by_sign[item.sign_id]
            and now["study"]
            and now["membership"] == choice.body["membership"]
        )
        result.append((item, choice.body["error"], valid))
    return result


def events(c, room, item):
    rows = c.execute(
        text("""SELECT e.pos,e.kind,e.recorded_at,e.occurred_at,p.digest
        FROM practice_event e JOIN evidence p ON e.proof_ref=p.id AND p.org_id=:org AND p.object_ref=e.item_id
        WHERE e.item_id=:id ORDER BY e.pos"""),
        {"id": item.id, "org": room.org},
    ).all()
    docs = market.records(c, room, "practice_step", item.id)
    complete = len(rows) == len(docs) and all(
        r.pos == d.revision == n and str(d.id) == r.digest and d.body["kind"] == r.kind
        for n, (r, d) in enumerate(zip(rows, docs), 1)
    )
    hints = [r for r in rows if r.kind == "hint"]
    status = (
        "unknown"
        if not complete or any(r.occurred_at is None for r in hints)
        else "seen"
        if hints
        else "none"
    )
    first = next((r for r in rows if r.kind == "first"), None)
    marks = c.execute(
        text("""SELECT revision,signed_at,recorded_at,is_correct,answer_pos FROM practice_decision
         WHERE item_id=:id ORDER BY revision"""),
        {"id": item.id},
    ).all()
    require(all(first and m.answer_pos == first.pos for m in marks))
    return rows, docs, first, marks, status, complete


def command(c, room, actor, uid, action, data):
    student = room.academy.students.get(actor.person)
    require(actor.role == "learner" and student)
    guard = tutoring.stamp(c, room, student)
    require(
        guard["study"]
        and guard["membership"] == data["membership"]
        and guard["control"] == data["control"]
        and not guard["taken"]
    )
    entry = next((it for it in details(c, room, student) if it[0].id == uid), None)
    require(entry and entry[2])
    item, error, _ = entry
    q = question(c, room, item.question_ref, error)
    rows, _, first, _, hint, complete = events(c, room, item)
    require(complete and len(rows) == data["expected_revision"])
    if action == "exposures":
        require(rows and rows[-1].kind == "hint" and rows[-1].occurred_at is None)
        c.execute(
            text("UPDATE practice_event SET occurred_at=clock_timestamp() WHERE item_id=:id AND pos=:n"),
            {"id": uid, "n": len(rows)},
        )
        require(tutoring.stamp(c, room, student) == guard)
        return uid, len(rows), "seen"
    require(hint != "unknown")
    if action == "hints":
        tier = 1 + sum(r.kind == "hint" for r in rows)
        require(data["tier"] == tier <= len(q["hints"]))
        event = {"kind": "hint", "tier": tier}
    else:
        require((first is None) == (data["kind"] == "first"))
        event = {"kind": data["kind"], "value": data["value"]}
    ref, pos = academy.append(c, room, actor, "practice_step", uid, event, "06")
    args = {
        "item": uid,
        "pos": pos,
        "kind": event["kind"],
        "proof": actor.proof(c, "practice_step", uid, str(ref)),
    }
    c.execute(
        text("""INSERT INTO practice_event VALUES(:item,:pos,:kind,:proof,clock_timestamp(),
        CASE WHEN :kind='hint' THEN NULL ELSE statement_timestamp() END)"""),
        args,
    )
    academy.acknowledge(c, actor, item.duty, "practice_release", item.target_ref)
    require(tutoring.stamp(c, room, student) == guard)
    return uid, pos, event["kind"]


def decide(c, room, actor, uid, data):
    student = room.academy.students.get(data["student"])
    require(actor.role == "instructor" and student)
    entry = next((i for i in details(c, room, student) if i[0].id == uid), None)
    require(entry)
    item, error, _ = entry
    _, _, first, marks, _, complete = events(c, room, item)
    require(complete and first and first.pos == data["first"] and len(marks) == data["expected_revision"])
    rev = len(marks) + 1
    ref, _ = academy.append(
        c,
        room,
        actor,
        "practice_verdict",
        uid,
        {
            "correct": data["correct"],
            "first": first.pos,
            "reason": data["reason"],
            "error": None if data["correct"] else error,
        },
    )
    c.execute(
        text("""INSERT INTO practice_decision VALUES
        (:id,:rev,:prev,:pos,'first',:correct,:actor,:proof,statement_timestamp(),clock_timestamp())"""),
        {
            "id": uid,
            "rev": rev,
            "prev": rev - 1 or None,
            "pos": first.pos,
            "correct": data["correct"],
            "actor": actor.person,
            "proof": actor.proof(c, "practice_mark", uid, str(ref)),
        },
    )
    return uid, rev, "marked"


def view(c, room, student, *, coach=False):
    entries = []
    attempts = []
    for item, error, valid in details(c, room, student):
        rows, docs, first, marks, hint, complete = events(c, room, item)
        q = question(c, room, item.question_ref, error)
        values = [d.body["value"] for d in docs if d.body["kind"] != "hint"]
        hints = [q["hints"][d.body["tier"] - 1] for d in docs if d.body["kind"] == "hint"]
        entry = {
            "id": item.id,
            "slot": item.slot,
            "round": item.round_id,
            "text": q["text"],
            "valid": valid,
            "error": error,
            "revision": len(rows),
            "hint": hint,
            "hints": hints,
            "tiers": len(q["hints"]),
            "first": first.pos if first else None,
            "answers": values,
            "decisions": [m.is_correct for m in marks],
            "received": bool(item.receipt_ref),
            "can_ack": bool(complete and rows and rows[-1].kind == "hint" and rows[-1].occurred_at is None),
        }
        if coach:
            entry["basis"] = q["basis"]
        entries.append(entry)
        if first:
            attempts.append(
                {
                    "learner": student.person,
                    "task": str(item.round_id),
                    "question": str(item.question_ref),
                    "skill": SKILL,
                    "seq": 1,
                    "submitted": first.occurred_at or first.recorded_at,
                    "recorded": first.recorded_at,
                    "verified": complete and bool(first.occurred_at),
                    "valid": True,
                    "hint": hint,
                    "marks": [
                        {
                            "rev": m.revision,
                            "signed": m.signed_at,
                            "recorded": m.recorded_at,
                            "correct": m.is_correct,
                            "error": None if m.is_correct else error,
                        }
                        for m in marks
                    ],
                }
            )
    end = academy.clock(c)
    score = learning.calculate(attempts, student.person, SKILL, end, end)
    score.update(
        assigned=len(entries),
        submitted=len(attempts),
        missing=len(entries) - len(attempts),
        seen=sum(i["hint"] == "seen" for i in entries),
        unknown=sum(i["hint"] == "unknown" for i in entries),
        as_of=end,
    )
    return {"items": entries, "score": score}
