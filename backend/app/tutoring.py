"""Structured, independently checked self-study. Each released segment is authorized afresh."""

from uuid import UUID, uuid4

from sqlalchemy import text

from . import academy, market, retrieval
from . import class_material as sources
from .desk import fingerprint, require
from .media_review import convolution


def control(c, room, student):
    row = c.execute(
        text("""SELECT t.taken,t.revision FROM thread_control t JOIN tutor_thread q ON q.id=t.thread_id
        WHERE q.person_id=:who AND q.class_id=:class AND q.id=:thread ORDER BY t.revision DESC LIMIT 1"""),
        {"who": student.person, "class": room.academy.id, "thread": student.thread},
    ).one_or_none()
    require(row)
    return row


def stamp(c, room, student):
    access = academy.access(c, room, student)
    state = control(c, room, student)
    return {**access, "thread": str(student.thread), "control": state.revision, "taken": state.taken}


def authorize(c, room, actor, request):
    student = room.academy.students.get(actor.person)
    require(actor.role == "learner" and student)
    now = stamp(c, room, student)
    require(now["study"] and request["membership"] == now["membership"])
    return student, now


def own(c, room, actor, target, kind):
    require(actor.role == "learner" and actor.person in room.academy.students)
    student = room.academy.students[actor.person]
    if kind == "thread":
        require(student.thread == target)
    elif kind == "answer":
        require(
            c.scalar(
                text("""SELECT a.id FROM answer_version a JOIN tutor_question q ON q.id=a.question_id
            WHERE a.id=:id AND q.thread_id=:thread"""),
                {"id": target, "thread": student.thread},
            )
        )
    return student


def explain(c, room, spec):
    """Closed teaching cases with synthetic query vectors. Never infer conditions from prose."""
    if spec["topic"] == "other":
        return "teacher", ["题型尚未核准，已转教师核查。"], [], []
    if any(spec[k] is None for k in ("a", "b", "t", "origin", "unit", "continuous")):
        return "clarify", ["请补充两个起点、宽度、高度、是否为连续时间及求值时刻。"], [], []
    if not all(spec[k] for k in ("origin", "unit", "continuous")):
        return "teacher", ["给定条件超出已核准范围，已转教师。"], [], []
    pages = sources.available(c, room)
    condition = sources.REVISED if sources.REVISED in pages else sources.ORIGINAL
    needed = [sources.RULE] if spec["topic"] == "shift" else [sources.RULE, condition]
    hits = []
    docs = tuple(
        retrieval.Document(UUID(p["location"]), p["text"], tuple(p["vector"]))
        for p in pages.values()
        if p["page"]
    )
    try:
        if docs:
            query = retrieval.Query(
                "连续矩形 平移 重叠长度 等宽 条件", (1.0, 1.0), docs[0].chunk, (), "tutor"
            )
            hits = [str(uid) for uid, _ in retrieval.rank(docs, query, 5).fused]
    except retrieval.Insufficient:
        hits = []
    if any(code not in pages or pages[code]["location"] not in hits for code in needed):
        return "teacher", ["可用依据不足，已转教师复核。"], [], hits
    a, b, t = (spec[k] for k in ("a", "b", "t"))
    refs = [sources.reference(pages[code]) for code in needed]
    reverse = f"[{t - b},{t}]"
    basis = "依据 · " + "、".join(r["label"] for r in refs)
    if spec["topic"] == "shift":
        if spec["claim"] is not None or sorted(t - x for x in (0, b)) != [t - b, t]:
            return "teacher", ["区间条件与数值结论无法匹配，已转教师。"], [], hits
        return (
            "verified",
            [basis + "。只说明翻转平移。", f"推导 · 将 [0,{b}] 翻转平移到 {reverse}。"],
            refs,
            hits,
        )
    result = dict(convolution(a, b)).get(t, 0)
    # Independent integer-width integration by counting complete unit intervals.
    check = sum(1 for x in range(a) if t - b <= x and x + 1 <= t)
    if result != check or (spec["claim"] is not None and spec["claim"] != check):
        return "teacher", ["结果存在冲突，已暂停自动解答并转教师。"], [], hits
    left, right = max(0, t - b), min(a, t)
    shared = f"交于 [{left},{right}]" if left <= right else "没有交集"
    shape = "等宽时为三角形" if a == b else "不等宽时有平顶"
    return (
        "verified",
        [
            basis + "。连续时间、从零开始、高度为 1，" + shape + "。",
            f"推导 · t={t} 时，[0,{a}] 与 {reverse} {shared}，重叠长度为 {result}，故卷积值为 {result}。",
        ],
        refs,
        hits,
    )


def save(c, room, actor, qid, rev, answer, access):
    state, parts, refs, hits = answer
    aid = uuid4()
    body = {"outcome": state, "parts": parts, "refs": refs, "retrieved": hits, "guard": access}
    ref, _ = academy.append(c, room, actor, "tutor_answer", qid, body, "06")
    c.execute(
        text("INSERT INTO answer_version VALUES(:id,:q,:rev,:body,:proof)"),
        {
            "id": aid,
            "q": qid,
            "rev": rev,
            "body": ref,
            "proof": actor.proof(c, "answer_controls", aid, fingerprint(access)),
        },
    )
    sources.bind(c, room, actor, "answer", aid, refs)
    return aid, ref


def ask(c, room, actor, thread, data):
    student = own(c, room, actor, thread, "thread")
    _, guard = authorize(c, room, actor, data)
    require(
        not guard["taken"]
        and data["control"] == guard["control"]
        and data["phase"] == guard["phase"]
        and data["exam_revision"] == guard["exam_revision"]
    )
    spec = data["problem"]
    qid = uuid4()
    question, _ = academy.append(
        c, room, actor, "study_problem", qid, {"problem": spec, "guard": guard}, "06"
    )
    c.execute(
        text("INSERT INTO tutor_question VALUES(:q,:thread,:rev,:ref,:proof)"),
        {
            "q": qid,
            "thread": thread,
            "rev": guard["control"],
            "ref": question,
            "proof": actor.proof(c, "question_eligibility", qid, fingerprint(guard)),
        },
    )
    answer = explain(c, room, spec)
    aid, ref = save(c, room, actor, qid, 1, answer, guard)
    if answer[0] == "teacher":
        academy.assignment(c, room, actor, "06", "coach", "teacher_question", qid, ref)
    require(stamp(c, room, student) == guard)
    return aid, 1, "queued"


def rows(c, student, aid=None):
    return c.execute(
        text("""SELECT a.id,a.question_id,a.revision,a.body_ref,q.question_ref,v.recorded_at,
        (SELECT count(*) FROM answer_segment WHERE answer_id=a.id AND sent_ref IS NOT NULL) sent,
        (SELECT coalesce(max(pos),0) FROM answer_segment WHERE answer_id=a.id) last_pos,
        x.old_id,x.duty_id,x.reason_ref,r.receipt_ref,
        (SELECT count(*) FROM answer_segment WHERE answer_id=x.old_id AND sent_ref IS NOT NULL) previous_sent,
        (SELECT max(revision) FROM answer_version WHERE question_id=q.id) newest
        FROM tutor_question q JOIN answer_version a ON a.question_id=q.id
        JOIN version_ref v ON a.body_ref=v.id LEFT JOIN answer_correction x ON x.new_id=a.id
        LEFT JOIN duty_receipt r ON r.duty_id=x.duty_id
        WHERE q.thread_id=:thread AND (CAST(:id AS uuid) IS NULL OR a.id=:id)
        ORDER BY v.recorded_at DESC,a.id"""),
        {"thread": student.thread, "id": aid},
    ).all()


def issued(c, room, row):
    require(row.last_pos == row.sent)
    trace = c.execute(
        text("""SELECT u.location_id,u.rev,u.scope_id,t.expected_count FROM use_target t
        LEFT JOIN actual_use u ON u.target_id=t.id
        WHERE t.answer_version_id=:id AND t.checked_ref IS NOT NULL ORDER BY u.pos"""),
        {"id": row.id},
    ).all()
    require(trace and len([r for r in trace if r.location_id]) == trace[0].expected_count)
    for obj in trace:
        if obj.location_id:
            code = next(
                (
                    k
                    for k, p in room.academy.lessons.items()
                    if p.grant == obj.scope_id and p.location == obj.location_id
                ),
                None,
            )
            if not code or not (p := sources.page(c, room, code)) or obj.rev != p["permit"]:
                return None
    body = academy.read(c, room, row.body_ref, "tutor_answer")
    refs = body["refs"]
    if not sources.still_valid(c, room, refs):
        return None
    require(
        len(refs) == trace[0].expected_count
        and [(r.location_id, r.rev, r.scope_id) for r in trace if r.location_id]
        == [(UUID(f["location"]), f["permit"], room.academy.lessons[f["code"]].grant) for f in refs]
    )
    return body


def send(c, room, actor, aid, data):
    student = own(c, room, actor, aid, "answer")
    _, now = authorize(c, room, actor, data)
    row = rows(c, student, aid)[0]
    require(row.revision == row.newest == 1 and not now["taken"] and data["cursor"] == row.sent)
    body = issued(c, room, row)
    require(body and body["guard"] == now and row.sent < len(body["parts"]))
    pos = row.sent + 1
    proof = actor.proof(c, "segment_control", aid, fingerprint([pos, now]))
    sent = actor.proof(c, "segment_authorized", aid, fingerprint([pos, body["parts"][pos - 1]]))
    c.execute(
        text("INSERT INTO answer_segment VALUES(:id,:pos,:proof,:sent)"),
        {"id": aid, "pos": pos, "proof": proof, "sent": sent},
    )
    require(stamp(c, room, student) == now and sources.still_valid(c, room, body["refs"]))
    return aid, pos, "released"


def history(c, room, student, guard, *, only=None):
    require(guard["study"])
    items = []
    for row in rows(c, student, only):
        if row.newest != row.revision:
            continue
        body = issued(c, room, row)
        if not body:
            continue
        fresh = guard == body["guard"] and not guard["taken"]
        if not row.sent and not row.old_id and not fresh:
            continue
        correction = None
        if row.old_id:
            change = market.latest(c, room, "correction_basis", row.id)
            require(change and change.body["old"] == str(row.old_id))
            correction = {"reason": change.body["reason"], "received": bool(row.receipt_ref)}
        count = row.previous_sent if row.old_id else row.sent
        require(0 <= count <= len(body["parts"]))
        question = academy.read(c, room, row.question_ref, "study_problem")["problem"]
        items.append(
            {
                "id": row.id,
                "at": row.recorded_at,
                "revision": row.revision,
                "problem": question,
                "outcome": body["outcome"] if count else "queued",
                "parts": body["parts"][:count],
                "refs": body["refs"] if count else [],
                "correction": correction,
                "cursor": count,
                "more": not row.old_id and fresh and count < len(body["parts"]),
            }
        )
    if guard != stamp(c, room, student):
        raise academy.ReadChanged()
    return items


def outstanding(c, thread, answer):
    return c.execute(
        text("""SELECT d.id,d.target_ref FROM duty d
            JOIN answer_version a ON d.target_ref=a.body_ref
            JOIN tutor_question q ON q.id=a.question_id AND d.effect_key=q.id::text||'/1'
            LEFT JOIN duty_receipt r ON r.duty_id=d.id WHERE d.kind='teacher_question'
            AND d.receiver='coach' AND d.source='06' AND q.thread_id=:thread AND a.id=:id AND r.duty_id IS NULL"""),
        {"thread": thread, "id": answer},
    ).one_or_none()


def teacher_action(c, room, actor, thread, action, data):
    student = next((s for s in room.academy.students.values() if s.thread == thread), None)
    require(student and actor.role == "coach")
    before = stamp(c, room, student)
    require(before["control"] == data["expected_revision"])
    if action == "notes":
        require(before["taken"] and before["study"])
        ref, rev = academy.append(
            c,
            room,
            actor,
            "teacher_note",
            thread,
            {
                "text": data["reason"],
                "control": before["control"],
                "reply": str(data["reply_to"]) if data["reply_to"] else None,
            },
            "06",
        )
        if data["reply_to"]:
            row = outstanding(c, thread, data["reply_to"])
            require(row)
            academy.acknowledge(c, actor, row.id, "teacher_question", row.target_ref)
        require(stamp(c, room, student) == before)
        return ref, rev, "noted"
    require(not data["reply_to"])
    takeover = action == "takeovers"
    require(before["taken"] != takeover and (takeover or before["study"]))
    rev = before["control"] + 1
    ref, _ = academy.append(
        c, room, actor, "teacher_control", thread, {"taken": takeover, "reason": data["reason"]}, "06"
    )
    c.execute(
        text("INSERT INTO thread_control VALUES(:thread,:rev,:taken,:actor,:proof)"),
        {
            "thread": thread,
            "rev": rev,
            "taken": takeover,
            "actor": actor.person,
            "proof": actor.proof(c, "teacher_control", thread, str(ref)),
        },
    )
    return thread, rev, "taken" if takeover else "returned"


def correction(c, room, actor, aid, data):
    info = sources.affected(c, room)
    require(
        actor.role == "coach"
        and info
        and info["approved"]
        and aid in info["answers"]
        and data["stop"] == info["stop"]
        and data["version"] == room.academy.lessons[sources.REVISED].scope.version
    )
    old = c.execute(
        text("""SELECT q.question_ref,q.id,q.thread_id FROM tutor_question q
        JOIN answer_version a ON q.id=a.question_id WHERE a.id=:id"""),
        {"id": aid},
    ).one()
    student = next((s for s in room.academy.students.values() if s.thread == old.thread_id), None)
    require(student)
    answer = explain(c, room, academy.read(c, room, old.question_ref, "study_problem")["problem"])
    require(answer[0] == "verified" and sources.REVISED in [r["code"] for r in answer[2]])
    new, ref = save(c, room, actor, old.id, 2, answer, stamp(c, room, student))
    doc, _ = academy.append(
        c,
        room,
        actor,
        "correction_basis",
        new,
        {
            "old": str(aid),
            "reason": data["reason"],
            "stop": str(info["stop"]),
            "version": str(data["version"]),
        },
        "06",
    )
    duty = academy.assignment(c, room, actor, "06", "learner", "answer_correction", aid, ref)
    c.execute(
        text("INSERT INTO answer_correction VALUES(:old,1,:new,:reason,:duty)"),
        {"old": aid, "new": new, "reason": actor.proof(c, "correct_answer", aid, str(doc)), "duty": duty},
    )
    return new, 2, "corrected"


def confirm(c, room, actor, aid, data):
    student = own(c, room, actor, aid, "answer")
    _, now = authorize(c, room, actor, data)
    row = rows(c, student, aid)[0]
    require(row.old_id and row.revision == row.newest and issued(c, room, row))
    receipt = academy.acknowledge(c, actor, row.duty_id, "answer_correction", row.body_ref)
    require(now == stamp(c, room, student))
    return receipt, row.revision, "received"


def learn(c, room, student, guard):
    if not guard["study"]:
        return {
            "notice": not guard["member"] and any(r.old_id and not r.receipt_ref for r in rows(c, student))
        }
    catalog = [
        dict(sources.reference(p), playable=bool(room.academy.lessons[k].clip))
        for k, p in sources.available(c, room).items()
    ]
    notes = [
        {"text": r.body["text"], "at": r.recorded_at}
        for r in market.records(c, room, "teacher_note", student.thread)
    ]
    items = history(c, room, student, guard)
    return {
        "notice": any(r["correction"] and not r["correction"]["received"] for r in items),
        "pages": catalog,
        "notes": notes,
        "history": items,
    }


def conversations(c, room):
    inbox = []
    for s in room.academy.students.values():
        state = stamp(c, room, s)
        queries = []
        for row in rows(c, s):
            if row.revision != row.newest:
                continue
            body = issued(c, room, row)
            if not body:
                continue
            question = academy.read(c, room, row.question_ref, "study_problem")["problem"]
            queries.append(
                {
                    "id": row.id,
                    "problem": question,
                    "outcome": body["outcome"],
                    "released": row.sent,
                    "waiting": bool(body["outcome"] == "teacher" and outstanding(c, s.thread, row.id)),
                    "parts": body["parts"][: row.sent],
                    "retrieved": len(body["retrieved"]),
                    "used": len(body["refs"]),
                    "at": row.recorded_at,
                }
            )
        inbox.append({"name": s.name, "student": s.person, **state, "questions": queries})
    return inbox
