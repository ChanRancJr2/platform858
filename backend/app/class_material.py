"""Class-specific pages, actual adoption and reviewed replacements in the synthetic course."""

from uuid import UUID, uuid4

from sqlalchemy import text

from . import academy, impact, market, rights, sourcing
from .desk import fingerprint, require
from .materials import current, decide

ORIGINAL = "v32-128"
REVISED = "v33-128"
RULE = "v32-126"
VIDEO = "recording"


def page(c, room, code):
    a = room.academy
    item = a.lessons.get(code)
    require(item and item.scope.purpose == "teaching" and item.scope.org == room.org)
    permit = current(c, item.scope)
    if not permit:
        return None
    info = academy.read(c, room, item.file, "lesson")
    check = market.latest(c, room, "lesson_review", item.scope.version)
    if not check or not check.body["allowed"]:
        return None
    require(
        permit.scope == item.grant
        and check.body["file"] == str(item.file)
        and check.body["permit"] == permit.rev
        and info["class"] == str(a.id)
        and info["code"] == code
        and info["version"] == str(item.scope.version)
    )
    require(
        c.scalar(
            text("""SELECT 1 FROM location l JOIN asset_version v ON v.id=l.asset_version_id
        JOIN applicability a ON a.id=:audience AND a.kind='class' AND a.target_id=:class
        WHERE l.id=:loc AND v.id=:id AND v.digest=:digest AND v.file_ref=:ref
        AND ((l.kind='page' AND l.page_no=:n AND l.region_ref=:ref AND l.page_no<=v.page_count)
          OR (l.kind='media' AND l.end_ms<=v.duration_ms AND :video))"""),
            {
                "audience": item.scope.audience,
                "class": a.id,
                "loc": item.location,
                "id": item.scope.version,
                "ref": item.file,
                "n": info["page"],
                "video": code == VIDEO,
                "digest": info["clip_digest"] if code == VIDEO else fingerprint(info),
            },
        )
    )
    return {**info, "permit": permit.rev, "location": str(item.location), "check": str(check.id)}


def available(c, room):
    return {code: p for code in room.academy.lessons if (p := page(c, room, code))}


def reference(p):
    return {k: p[k] for k in ("code", "label", "version", "location", "permit", "check")}


def still_valid(c, room, refs):
    return all((p := page(c, room, ref["code"])) and reference(p) == ref for ref in refs)


def bind(c, room, actor, kind, subject, uses):
    require(kind in ("answer", "solution") and len({r["code"] for r in uses}) == len(uses))
    require(still_valid(c, room, uses))
    target = uuid4()
    args = {
        "id": target,
        "answer": subject if kind == "answer" else None,
        "solution": subject if kind == "solution" else None,
        "proof": actor.proof(c, "adoption_manifest", target, fingerprint(uses)),
        "n": len(uses),
    }
    c.execute(
        text("""INSERT INTO use_target(id,answer_version_id,solution_version_id,manifest_ref,expected_count)
       VALUES(:id,:answer,:solution,:proof,:n)"""),
        args,
    )
    for i, ref in enumerate(uses, 1):
        use = uuid4()
        c.execute(
            text("""INSERT INTO actual_use VALUES(:id,:target,'basis',:pos,:v,:loc,:scope,:rev,:basis)"""),
            {
                "id": use,
                "target": target,
                "pos": i,
                "v": UUID(ref["version"]),
                "loc": UUID(ref["location"]),
                "scope": room.academy.lessons[ref["code"]].grant,
                "rev": ref["permit"],
                "basis": actor.proof(c, "teaching_basis", use, fingerprint(ref)),
            },
        )
    require(
        c.execute(
            text("""UPDATE use_target SET checked_ref=:checked
        WHERE id=:target AND expected_count=(SELECT count(*) FROM actual_use WHERE target_id=:target)"""),
            {"target": target, "checked": actor.proof(c, "adoption_checked", target, fingerprint(uses))},
        ).rowcount
        == 1
    )


def solution(c, room, actor, code, revision):
    pages = [reference(page(c, room, k)) for k in (RULE, code)]
    question = room.academy.bank["height"]
    uid = uuid4()
    ref, _ = academy.append(
        c, room, actor, "answer_key", question, {"refs": pages, "value": "1", "rule": "overlap"}
    )
    c.execute(
        text("INSERT INTO solution_version VALUES(:id,:q,:rev,:body,:proof)"),
        {
            "id": uid,
            "q": question,
            "rev": revision,
            "body": ref,
            "proof": actor.proof(c, "solution_basis", uid, str(ref)),
        },
    )
    bind(c, room, actor, "solution", uid, pages)
    return uid


def review(c, room, actor, code, allowed, permit, reason):
    item = room.academy.lessons[code]
    return academy.append(
        c,
        room,
        actor,
        "lesson_review",
        item.scope.version,
        {"file": str(item.file), "allowed": allowed, "permit": permit, "reason": reason},
    )


def stop(c, room, actor, data):
    """The manager owns the grant. A factual stop also blocks the shared publication basis."""
    code = data["code"]
    p = page(c, room, code)
    require(
        actor.role == "manager"
        and code in (ORIGINAL, VIDEO)
        and p
        and p["permit"] == data["expected_revision"]
    )
    item = room.academy.lessons[code]
    reason = data["reason"]
    ref, _ = review(c, room, actor, code, False, p["permit"] + 1, reason)
    off = decide(
        c,
        item.scope,
        expected=p["permit"],
        allow=False,
        person=actor.person,
        reason=actor.proof(c, "permit_reason", item.grant, str(ref)),
        scan=actor.proof(c, "suspension_scan", item.grant, fingerprint([str(ref), str(room.plan)])),
    )
    suspension = c.scalar(
        text("SELECT id FROM suspension WHERE scope_id=:id AND rev=:rev"), {"id": off.scope, "rev": off.rev}
    )
    require(suspension)
    if code == ORIGINAL:
        packet = room.sources.get(item.scope.version)
        require(packet and rights.manages(c, room, actor, item.scope.version))
        public = current(c, packet.scope)
        if public:
            rights.stop(
                c,
                room,
                actor,
                item.scope.version,
                {
                    "expected_revision": public.rev,
                    "binding": fingerprint(sourcing.packet_body(c, packet)),
                    "reason": reason,
                },
            )
        elif not rights.suspension(c, packet):
            # Fail closed even if nobody has yet signed the publication.
            decide(
                c,
                packet.scope,
                expected=0,
                allow=False,
                person=actor.person,
                reason=actor.proof(c, "permit_reason", packet.target.scope, str(ref)),
                scan=actor.proof(c, "suspension_scan", packet.target.scope, str(ref)),
            )
    return suspension, off.rev, "suspended"


def affected(c, room):
    item = room.academy.lessons[ORIGINAL]
    stop_id = c.scalar(
        text("SELECT id FROM suspension WHERE scope_id=:id ORDER BY rev DESC LIMIT 1"), {"id": item.grant}
    )
    if not stop_id:
        return None
    ids = impact.affected(c, room.org, stop_id)["targets"]
    refs = c.execute(
        text("""SELECT t.answer_version_id,t.solution_version_id,
        EXISTS(SELECT 1 FROM answer_segment WHERE answer_id=t.answer_version_id AND sent_ref IS NOT NULL) sent,
        EXISTS(SELECT 1 FROM answer_correction WHERE old_id=t.answer_version_id AND new_id IS NOT NULL) corrected
        FROM use_target t WHERE t.id=ANY(:ids)"""),
        {"ids": ids},
    ).all()
    publication = rights.suspension(c, room.sources[item.scope.version])
    impacted = impact.affected(c, room.org, publication.id) if publication else {}
    old = market.latest(c, room, "lesson_review", item.scope.version)
    return {
        "stop": stop_id,
        "reason": old.body["reason"],
        "at": old.recorded_at,
        "answers": [r.answer_version_id for r in refs if r.sent and not r.corrected],
        "unreleased": sum(bool(r.answer_version_id and not r.sent) for r in refs),
        "corrected": sum(r.corrected for r in refs),
        "solutions": [r.solution_version_id for r in refs if r.solution_version_id],
        "publications": len(impacted.get("targets", [])),
        "approved": bool(page(c, room, REVISED)),
    }


def approve(c, room, actor, data):
    info = affected(c, room)
    require(actor.role == "instructor" and info and info["stop"] == data["stop"] and not info["approved"])
    item = room.academy.lessons[REVISED]
    require(data["version"] == item.scope.version and current(c, item.scope) and len(info["solutions"]) == 1)
    permit = current(c, item.scope)
    require(permit.scope == item.grant)
    review(c, room, actor, REVISED, True, permit.rev, data["reason"])
    new = solution(c, room, actor, REVISED, 2)
    academy.append(
        c,
        room,
        actor,
        "solution_review",
        info["solutions"][0],
        {"stop": str(info["stop"]), "replacement": str(new), "reason": data["reason"]},
    )
    return new, 2, "approved"


def staff(c, room, actor):
    require(actor.role in ("coach", "instructor", "manager"))
    items = available(c, room)
    info = affected(c, room)
    if info:
        if actor.role == "coach":
            info["worklist"] = []
            for s in room.academy.students.values():
                for row in c.execute(
                    text("""SELECT a.id,q.question_ref FROM answer_version a
                       JOIN tutor_question q ON q.id=a.question_id WHERE q.thread_id=:thread AND a.id=ANY(:ids)"""),
                    {"thread": s.thread, "ids": info["answers"]},
                ):
                    info["worklist"].append(
                        {
                            "id": row.id,
                            "name": s.name,
                            "problem": academy.read(c, room, row.question_ref, "study_problem")["problem"],
                        }
                    )
        if actor.role != "coach":
            info["pending"] = len(info.pop("answers"))
        if actor.role == "instructor" and not info["approved"]:
            item = room.academy.lessons[REVISED]
            require(current(c, item.scope))
            info["candidate"] = academy.read(c, room, item.file, "lesson")
        info["notified"] = c.scalar(
            text("""SELECT count(*) FROM answer_correction x JOIN duty_receipt r ON r.duty_id=x.duty_id
           JOIN answer_version a ON a.id=x.old_id JOIN tutor_question q ON a.question_id=q.id
           JOIN tutor_thread t ON q.thread_id=t.id WHERE t.class_id=:id"""),
            {"id": room.academy.id},
        )
    return {"pages": [reference(p) for p in items.values()], "impact": info}
