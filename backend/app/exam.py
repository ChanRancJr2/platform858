"""One synthetic scheduled examination. Issued papers and signed grades remain immutable."""

from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import text

from . import academy, market
from . import class_material as lessons
from .desk import fingerprint, require

ERRORS = ("plot", "overlap", "piece", "shift", "other")


def approved(c, room, ref):
    question = academy.read(c, room, ref, "exam_question")
    require(question["reviewed"] and question["class"] == str(room.academy.id))
    return question


def options(c, room):
    return [
        {"code": code, "prompt": q["prompt"], "criteria": [p["label"] for p in q["points"]]}
        for code, ref in room.academy.bank.items()
        for q in [approved(c, room, ref)]
    ]


def create(c, room, actor, data):
    a = room.academy
    require(actor.role == "instructor" and not academy.paper(c, room))
    start, due, release = [data[k] for k in ("start", "due", "release")]
    now = academy.clock(c)
    require(now - timedelta(minutes=2) <= start < due <= release and now < due)
    roster = data["students"]
    require(
        len(set(roster)) == len(roster)
        and all(pid in a.students and academy.membership(c, room, a.students[pid]).active for pid in roster)
    )
    questions, points = [], []
    for slot, item in enumerate(data["questions"], 1):
        code = item["code"]
        require(code in a.bank and not any(q["code"] == code for q in questions))
        ref = a.bank[code]
        question = approved(c, room, ref)
        require(len(item["scale"]) == len(question["points"]))
        questions.append({"slot": slot, "code": code, "prompt": question["prompt"], "ref": str(ref)})
        for n, (criterion, units) in enumerate(zip(question["points"], item["scale"], strict=True), 1):
            points.append(
                {"slot": slot, "point": n, "label": criterion["label"], "max": units, "question": str(ref)}
            )
    body = {
        "class": str(a.id),
        "roster": [str(s) for s in roster],
        "start": start.isoformat(),
        "due": due.isoformat(),
        "release": release.isoformat(),
        "questions": questions,
    }
    paper, _ = academy.append(c, room, actor, "class_paper", a.exam, body)
    rubric, _ = academy.append(
        c, room, actor, "class_rubric", a.exam, {"exam": str(a.exam), "points": points}
    )
    args = {
        "id": a.exam,
        "paper": paper,
        "rubric": rubric,
        "roster": actor.proof(c, "exam_roster", a.exam, fingerprint(body["roster"])),
    }
    c.execute(text("INSERT INTO exam VALUES(:id,:paper,:rubric,:roster)"), args)
    for point in points:
        c.execute(
            text("INSERT INTO rubric_point VALUES(:id,:slot,:point,:q,:max)"),
            dict(point, id=a.exam, q=UUID(point["question"])),
        )
    for pid in roster:
        proof = actor.proof(c, "exam_notice_queued", pid, str(paper))
        guard = actor.proof(c, "exam_schedule", pid, fingerprint(body))
        args = {"exam": a.exam, "who": pid, "proof": proof, "guard": guard}
        c.execute(text("INSERT INTO exam_member VALUES(:exam,:who,:proof)"), args)
        c.execute(text("INSERT INTO exam_control VALUES(:exam,:who,1,true,:guard)"), args)
    return a.exam, 1, "scheduled"


def end(c, room, actor, target, data):
    a = room.academy
    paper = academy.paper(c, room)
    require(actor.role == "instructor" and a.exam == target and paper and data["version"] == paper["version"])
    for person in paper["roster"]:
        pid = UUID(person)
        phase, rev = academy.restriction(c, room, a.students[pid])
        require(phase in ("exam", "holding") and rev == data["expected_revision"])
        ref, _ = academy.append(
            c, room, actor, "exam_unlock", pid, {"exam": str(target), "reason": data["reason"]}
        )
        c.execute(
            text("INSERT INTO exam_control VALUES(:exam,:person,:rev,false,:proof)"),
            {
                "exam": target,
                "person": pid,
                "rev": rev + 1,
                "proof": actor.proof(c, "exam_release", pid, str(ref)),
            },
        )
    return target, rev + 1, "closed"


def received(c, room, student):
    return c.execute(
        text("""SELECT id,answer_ref,received_at,receipt_ref,duty_id FROM paper_receipt
        WHERE exam_id=:exam AND person_id=:person"""),
        {"exam": room.academy.exam, "person": student.person},
    ).one_or_none()


def slip(row):
    return {"id": row.id, "at": row.received_at, "receipt": row.receipt_ref} if row else None


def verified_submission(c, room, id):
    row = c.execute(
        text("""SELECT id,person_id,answer_ref,received_at,receipt_ref,duty_id
        FROM paper_receipt WHERE id=:id AND exam_id=:exam"""),
        {"id": id, "exam": room.academy.exam},
    ).one_or_none()
    require(row and row.person_id in room.academy.students)
    return row


def check_notice(c, room, actor, student_id, data):
    a = room.academy
    student = a.students.get(student_id)
    require(actor.role == "instructor" and student and not received(c, room, student))
    require(academy.restriction(c, room, student)[0] in ("holding", "closed"))
    row = market.latest(c, room, "exam_notice", student_id)
    require(
        (row.revision if row else 0) == data["expected_revision"]
        and not (row and row.body["status"] == "delivered")
    )
    ref, revision = academy.append(
        c,
        room,
        actor,
        "exam_notice",
        student_id,
        {"exam": str(a.exam), "status": data["status"], "reason": data["reason"]},
    )
    return ref, revision, data["status"]


def slot_id(item):
    return item["slot"], item["point"]


def ordered(items, criteria):
    by_key = {slot_id(item): item for item in items}
    require(len(items) == len(by_key) == len(criteria) and all(slot_id(p) in by_key for p in criteria))
    return [by_key[slot_id(p)] for p in criteria]


def submit(c, room, actor, target, data):
    a = room.academy
    student = a.students.get(actor.person)
    require(actor.role == "learner" and student and target == a.exam)
    before = academy.access(c, room, student)
    require(before["member"] and before["membership"] == data["membership"] and before["phase"] != "outside")
    paper = academy.paper(c, room)
    require(paper and paper["version"] == data["version"])
    answers = ordered(data["answers"], paper["rubric"]["points"])
    existing = received(c, room, student)
    if existing:
        require(academy.read(c, room, existing.answer_ref, "exam_response")["answers"] == answers)
        return existing.id, 1, "received"
    require(before["phase"] == "exam")
    receipt = uuid4()
    ref, _ = academy.append(
        c,
        room,
        actor,
        "exam_response",
        receipt,
        {"paper": str(paper["version"]), "answers": answers, "membership": before["membership"]},
    )
    job = academy.assignment(c, room, actor, "05", "instructor", "mark_paper", receipt, ref)
    proof = actor.proof(c, "submission_receipt", receipt, str(ref))
    c.execute(
        text("""INSERT INTO paper_receipt VALUES(:id,:exam,:person,:answer,clock_timestamp(),:proof,:job)"""),
        {"id": receipt, "exam": a.exam, "person": actor.person, "answer": ref, "proof": proof, "job": job},
    )
    require(academy.access(c, room, student) == before)
    return receipt, 1, "received"


def basis(c, room, paper):
    """A stopped answer key cannot be used for new suggestions or signatures."""
    if not any(q["code"] == "height" for q in paper["questions"]):
        return str(paper["version"])
    row = c.execute(
        text("""SELECT id,body_ref FROM solution_version WHERE question_ref=:q
       ORDER BY revision DESC LIMIT 1"""),
        {"q": room.academy.bank["height"]},
    ).one_or_none()
    if not row:
        return None
    body = academy.read(c, room, row.body_ref, "answer_key")
    return str(row.id) if lessons.still_valid(c, room, body["refs"]) else None


def candidates(c, room, actor, rid, data):
    """A reproducible, rubric-constrained suggestion. A null call FK means no provider response."""
    row = verified_submission(c, room, rid)
    require(
        actor.role == "instructor"
        and academy.restriction(c, room, room.academy.students[row.person_id])[0] == "closed"
    )
    paper = academy.paper(c, room)
    previous = market.latest(c, room, "rubric_candidate", rid)
    approved_basis = basis(c, room, paper)
    require(
        approved_basis
        and data["version"] == paper["version"]
        and (not previous or previous.body["basis"] != approved_basis)
    )
    points = paper["rubric"]["points"]
    answers = ordered(academy.read(c, room, row.answer_ref, "exam_response")["answers"], points)
    proposals = []
    for p, answer in zip(points, answers, strict=True):
        criterion = approved(c, room, UUID(p["question"]))["points"][p["point"] - 1]
        equal = answer["value"] in criterion["accepted"]
        proposals.append(
            {
                "slot": p["slot"],
                "point": p["point"],
                "units": p["max"] if equal else 0,
                "error": None if equal else criterion["error"],
                "basis": criterion["basis"],
            }
        )
    late = bool(latest_sign(c, rid))
    ref, rev = academy.append(
        c,
        room,
        actor,
        "rubric_candidate",
        rid,
        {
            "points": proposals,
            "late": late,
            "version": str(paper["version"]),
            "response": str(row.answer_ref),
            "mode": "simulated-rubric",
            "basis": approved_basis,
        },
        "04",
    )
    return ref, rev, "late" if late else "candidate"


def latest_sign(c, rid):
    return c.execute(
        text("""SELECT id,revision,teacher_id,signed_at FROM grade_sign
        WHERE receipt_id=:rid ORDER BY revision DESC LIMIT 1"""),
        {"rid": rid},
    ).one_or_none()


def pending(c, room, rid):
    row = c.execute(
        text("SELECT id,sign_id FROM appeal WHERE receipt_id=:r AND resolved_ref IS NULL"), {"r": rid}
    ).one_or_none()
    if row:
        evidence = market.latest(c, room, "grade_appeal", row.id)
        require(evidence and evidence.body["sign"] == str(row.sign_id))
        return {
            "id": row.id,
            "sign": row.sign_id,
            "slot": evidence.body["slot"],
            "point": evidence.body["point"],
            "reason": evidence.body["reason"],
        }
    return None


def signed(c, room, rid):
    rows = c.execute(
        text("""SELECT s.id,s.revision,s.signed_at,p.id decision,p.units,p.revision point_revision,
        p.slot,p.point,b.max_units FROM grade_sign s JOIN grade_item i ON i.sign_id=s.id
        JOIN point_decision p ON p.id=i.decision_id JOIN rubric_point b ON (b.exam_id,b.slot,b.point)=(p.exam_id,p.slot,p.point)
        WHERE s.receipt_id=:rid ORDER BY s.revision,p.slot,p.point"""),
        {"rid": rid},
    )
    versions = {}
    for row in rows:
        item = versions.setdefault(
            row.id, {"id": row.id, "revision": row.revision, "at": row.signed_at, "points": [], "total": 0}
        )
        doc = market.latest(c, room, "point_reason", row.decision)
        require(
            doc and doc.revision == 1 and doc.body["receipt"] == str(rid) and doc.body["units"] == row.units
        )
        item["points"].append(
            {
                "slot": row.slot,
                "point": row.point,
                "decision": row.decision,
                "revision": row.point_revision,
                "units": row.units,
                "max": row.max_units,
                "error": doc.body["error"],
                "reason": doc.body["reason"],
            }
        )
        item["total"] += row.units
    return list(versions.values())


def appeal(c, room, actor, target, data):
    row = verified_submission(c, room, data["receipt"])
    student = room.academy.students[row.person_id]
    now = academy.access(c, room, student)
    require(
        actor.role == "learner"
        and row.person_id == actor.person
        and now["study"]
        and now["membership"] == data["membership"]
    )
    prev = latest_sign(c, row.id)
    require(prev and prev.id == target and not pending(c, room, row.id))
    require(
        c.scalar(
            text("SELECT 1 FROM grade_item WHERE sign_id=:id AND slot=:slot AND point=:point"),
            {"id": target, "slot": data["slot"], "point": data["point"]},
        )
    )
    aid = uuid4()
    ref, _ = academy.append(
        c,
        room,
        actor,
        "grade_appeal",
        aid,
        {"sign": str(target), "slot": data["slot"], "point": data["point"], "reason": data["reason"]},
    )
    c.execute(
        text("""INSERT INTO appeal(id,receipt_id,sign_id,filed_ref) VALUES(:id,:rid,:old,:proof)"""),
        {"id": aid, "rid": row.id, "old": target, "proof": actor.proof(c, "appeal", aid, str(ref))},
    )
    return aid, prev.revision, "filed"


def sign(c, room, actor, target, data):
    """Validate before the operation receipt. Finalize inside that same transaction."""
    row = verified_submission(c, room, data["receipt"])
    require(academy.restriction(c, room, room.academy.students[row.person_id])[0] == "closed")
    previous = latest_sign(c, row.id)
    paper = academy.paper(c, room)
    require(
        data["version"] == paper["version"]
        and basis(c, room, paper)
        and data["expected_revision"] == (previous.revision if previous else 0)
    )
    case = pending(c, room, row.id)
    points = paper["rubric"]["points"]
    if not previous:
        require(actor.role == "instructor" and target == row.id and not case)
    else:
        require(
            actor.role == "moderator"
            and case
            and previous.id == target == case["sign"]
            and case["id"] == data["appeal"]
        )
        points = [p for p in points if slot_id(p) == slot_id(case)]
        require(len(points) == 1)
    for criterion, mark in zip(points, ordered(data["marks"], points), strict=True):
        require(
            mark["units"] <= criterion["max"]
            and (mark["units"] == criterion["max"]) == (mark["error"] is None)
        )
    return uuid4(), data["expected_revision"] + 1, "revised" if previous else "signed"


def finalize(c, room, actor, item, data):
    rid = data["receipt"]
    row = verified_submission(c, room, rid)
    sid, rev = item["resource_id"], item["revision"]
    previous = latest_sign(c, rid)
    args = {
        "id": sid,
        "rid": rid,
        "rev": rev,
        "old": previous.revision if previous else None,
        "actor": actor.person,
        "proof": actor.proof(
            c, "grade_signature", sid, fingerprint([str(rid), rev, data["reason"], data["marks"]])
        ),
        "op": item["operation_id"],
    }
    c.execute(
        text("""INSERT INTO grade_sign VALUES(:id,:rid,:rev,:old,:actor,:proof,:op,clock_timestamp())"""),
        args,
    )
    paper = academy.paper(c, room)
    rubric = paper["rubric"]["points"]
    approved_basis = basis(c, room, paper)
    require(approved_basis)
    ref, _ = academy.append(
        c,
        room,
        actor,
        "signature_basis",
        sid,
        {
            "reason": data["reason"],
            "receipt": str(rid),
            "revision": rev,
            "version": str(data["version"]),
            "basis": approved_basis,
        },
    )
    pending_marks = {slot_id(m): m for m in data["marks"]}
    for p in rubric:
        mark = pending_marks.get(slot_id(p))
        prev = c.execute(
            text("""SELECT p.id,p.revision FROM grade_item i JOIN point_decision p ON i.decision_id=p.id
            WHERE i.sign_id=:sign AND i.receipt_id=:receipt AND i.slot=:slot AND i.point=:point"""),
            dict(p, sign=previous.id if previous else None, receipt=rid),
        ).one_or_none()
        if mark:
            decision = uuid4()
            doc, _ = academy.append(c, room, actor, "point_reason", decision, {**mark, "receipt": str(rid)})
            c.execute(
                text(
                    """INSERT INTO point_decision VALUES(:d,:rid,:exam,:slot,:point,:rev,:units,:actor,NULL,:proof)"""
                ),
                dict(
                    mark,
                    d=decision,
                    rid=rid,
                    exam=room.academy.exam,
                    rev=prev.revision + 1 if prev else 1,
                    actor=actor.person,
                    proof=actor.proof(c, "rubric_basis", decision, str(doc)),
                ),
            )
        else:
            require(prev)
            decision = prev.id
        c.execute(
            text("INSERT INTO grade_item VALUES(:rid,:id,:slot,:point,:decision)"),
            dict(p, rid=rid, id=sid, decision=decision),
        )
    if previous:
        job = academy.assignment(c, room, actor, "05", "06", "review_practice", rid, ref, rev)
        require(
            c.execute(
                text("""UPDATE appeal SET resolved_ref=:proof,new_sign_id=:id,duty_id=:job
            WHERE id=:appeal AND sign_id=:prev AND receipt_id=:rid AND resolved_ref IS NULL"""),
                dict(args, job=job, appeal=data["appeal"], prev=previous.id),
            ).rowcount
            == 1
        )
        from .practice import reconcile

        reconcile(c, room, actor, rid, job, ref, rev)
    else:
        academy.acknowledge(c, actor, row.duty_id, "mark_paper", row.answer_ref)


def paper_view(c, room, student, guard):
    if not guard["member"] or guard["phase"] == "outside":
        return None
    paper = academy.paper(c, room)
    row = received(c, room, student)
    result = {
        "id": room.academy.exam,
        "version": paper["version"],
        "receipt": slip(row),
        **{key: paper[key] for key in ("start", "due", "release")},
    }
    if guard["phase"] == "exam" and not row:
        result["questions"] = [{"slot": q["slot"], "prompt": q["prompt"]} for q in paper["questions"]]
        result["points"] = [
            {k: p[k] for k in ("slot", "point", "label", "max")} for p in paper["rubric"]["points"]
        ]
    if guard["phase"] == "closed" and row:
        result["grades"] = signed(c, room, row.id)
        result["pending"] = pending(c, room, row.id)
    return result


def _dispute_key(point):
    return point["slot"], point["point"]


def staff(c, room, actor):
    require(actor.role in ("instructor", "moderator"))
    a = room.academy
    paper = academy.paper(c, room)
    people = [
        {"student": s.person, "name": s.name, "active": academy.membership(c, room, s).active}
        for s in a.students.values()
    ]
    if not paper:
        return {"learners": people, "bank": options(c, room)} if actor.role == "instructor" else {}
    reviewing = actor.role == "moderator"
    disputed = set()
    result = []
    for item in people:
        student = a.students[item["student"]]
        phase, rev = academy.restriction(c, room, student)
        if phase == "outside":
            continue
        row = received(c, room, student)
        case = pending(c, room, row.id) if row else None
        if reviewing:
            if not case or phase != "closed":
                continue
            dispute = _dispute_key(case)
            disputed.add(dispute)
        status = market.latest(c, room, "exam_notice", student.person)
        entry = dict(
            item,
            phase=phase,
            revision=rev,
            receipt=slip(row),
            pending=case,
            notice=status.body["status"] if status else "pending",
            notice_revision=status.revision if status else 0,
        )
        if row and phase == "closed":
            entry["answers"] = academy.read(c, room, row.answer_ref, "exam_response")["answers"]
            entry["grades"] = signed(c, room, row.id)
            current_basis = basis(c, room, paper)
            entry["blocked"] = not current_basis
            if reviewing:
                # A second open appeal never widens access to this learner's other answers.
                entry["answers"] = [v for v in entry["answers"] if _dispute_key(v) == dispute]
                for grade in entry["grades"]:
                    grade["points"] = [p for p in grade["points"] if _dispute_key(p) == dispute]
            else:
                proposal = market.latest(c, room, "rubric_candidate", row.id)
                if proposal and current_basis and proposal.body["basis"] == current_basis:
                    entry["candidate"] = {"points": proposal.body["points"], "late": proposal.body["late"]}
        result.append(entry)
    points = paper["rubric"]["points"]
    questions = paper["questions"]
    if reviewing:
        if not disputed:
            return {}
        slots = {slot for slot, _ in disputed}
        points = [
            {k: p[k] for k in ("slot", "point", "label", "max")} for p in points if _dispute_key(p) in disputed
        ]
        questions = [{"slot": q["slot"], "prompt": q["prompt"]} for q in questions if q["slot"] in slots]
    return {
        "exam": a.exam,
        "version": paper["version"],
        "points": points,
        "questions": questions,
        "start": paper["start"],
        "due": paper["due"],
        "release": paper["release"],
        "learners": result,
    }
