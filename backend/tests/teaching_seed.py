"""Synthetic enrollment, approved prompts and pages. Only used by the opt-in, disposable lab."""

from dataclasses import replace
from uuid import uuid4

from app import academy, desk, exam
from app import class_material as lessons
from app.campaign import Operator
from app.materials import Permit, Scope, decide
from campaign_lab import local, permit
from desk_lab import login
from sqlalchemy import text

PEOPLE = {"alice": "甲同学", "bo": "乙同学", "chen": "丙同学", "dan": "丁同学"}
STAFF = ("instructor", "coach", "moderator", "registrar")


def membership(c, room, actor, person, class_id):
    member = uuid4()
    args = {
        "id": member,
        "person": person,
        "class": class_id,
        "who": actor.person,
        "why": actor.proof(c, "member_grant", member, str(person)),
    }
    c.execute(text("INSERT INTO identity_scope VALUES(:id,'member',:person,NULL,:class,NULL)"), args)
    c.execute(text("INSERT INTO identity_decision VALUES(:id,1,NULL,true,now(),NULL,:who,:why,now())"), args)
    c.execute(text("UPDATE identity_scope SET current_rev=1 WHERE id=:id"), args)
    return member


def register(c, room, actor, student, class_id):
    args = {
        "id": student.thread,
        "student": student.person,
        "class": class_id,
        "actor": actor.person,
        "proof": actor.proof(c, "initial_control", student.thread, str(class_id)),
    }
    c.execute(text("INSERT INTO tutor_thread VALUES(:id,:student,:class)"), args)
    c.execute(text("INSERT INTO thread_control VALUES(:id,1,false,:actor,:proof)"), args)


def contents(c, room, actor, class_id):
    def score(label, answers, error, basis):
        return {"label": label, "accepted": answers, "error": error, "basis": basis}

    def item(prompt, points):
        return academy.append(
            c,
            room,
            actor,
            "exam_question",
            uuid4(),
            {"class": str(class_id), "prompt": prompt, "points": points, "reviewed": True},
        )[0]

    bank = {
        "height": item(
            "两个从零开始、高度 1、宽 2 的连续矩形在 t=3 时卷积值是多少？",
            [
                score("重叠区间", ["[1,2]", "[1，2]"], "overlap", "比较两个区间的左右端点"),
                score("卷积值", ["1", "1.0"], "piece", "高度为 1，积分等于交集长度"),
            ],
        ),
        "plot": item(
            "同起点、高 1 的连续矩形宽度为 1 和 3。卷积顶部呈什么形状？",
            [score("顶部形状", ["平顶", "梯形", "平顶梯形"], "plot", "不等宽时存在完全重叠的区间")],
        ),
        "shift": item(
            "把 [0,2] 翻转平移到 t=5，写出新区间。",
            [score("平移区间", ["[3,5]", "[3，5]"], "shift", "新区间左端为 t 减去宽度")],
        ),
    }
    practice = {}
    for error in exam.ERRORS:
        refs = []
        for n in range(1, 5):
            a, b, t = n + 1, n + 2, n + 3
            first = "从零开始的两个连续矩形，高均为 1，宽分别为 " + str(a) + " 和 " + str(b) + "。"
            detail, basis, hint = {
                "plot": ("平顶从哪一刻开始？", str(a), "较短的矩形何时刚好被覆盖？"),
                "overlap": (f"t={t} 时重叠区间的长度？", str(n), "求出交集的两端，再用右端减左端。"),
                "piece": (f"t={n} 时的卷积值？", str(n), "先判断处于上升、平台还是下降段。"),
                "shift": (f"将后者翻转平移至 t={t + 1}，左端点是多少？", "2", "从当前时刻减去后者宽度。"),
                "other": ("卷积的最大值是多少？", str(a), "最大重叠长度等于较短矩形的宽度。"),
            }[error]
            ref, _ = academy.append(
                c,
                room,
                actor,
                "practice_question",
                uuid4(),
                {
                    "reviewed": True,
                    "error": error,
                    "class": str(class_id),
                    "text": first + detail,
                    "basis": hint + " 参考值 " + basis,
                    "hints": ["画出两个矩形的支撑区间。", hint],
                },
            )
            refs.append(ref)
        practice[error] = tuple(refs)
    return bank, practice


def files(c, room, actor, class_id):
    audience = uuid4()
    c.execute(
        text("INSERT INTO applicability VALUES(:id,:org,'class',:target)"),
        {"id": audience, "org": room.org, "target": class_id},
    )
    result = {}
    for code, label, page, content, vector in [
        (
            lessons.RULE,
            "V3.2 第 126 页",
            126,
            "两个连续矩形从零开始且高度均为 1。翻转平移后用交集的长度计算卷积。",
            [1.0, 0.0],
        ),
        (
            lessons.ORIGINAL,
            "V3.2 第 128 页",
            128,
            "等宽时为三角形，不等宽时有平顶。图注中两段宽度均标为 a。",
            [0.0, 1.0],
        ),
        (
            lessons.REVISED,
            "V3.3 第 128 页",
            128,
            "图注应分别标为 a、b。仅等宽时为三角形，不等宽时有平顶。",
            [0.0, 1.0],
        ),
        ("example", "V3.2 第 130 页", 130, "连续矩形的重叠实例，复习附页。", [0.2, 0.1]),
        (lessons.VIDEO, "课上录像节选", None, "合成课程复习片 · DY-B 补全等宽条件版。", [0.0, 0.0]),
    ]:
        version, loc, asset, grant = uuid4(), uuid4(), uuid4(), uuid4()
        data = {
            "class": str(class_id),
            "version": str(version),
            "code": code,
            "label": label,
            "page": page,
            "text": content,
            "vector": vector,
            "attachment": label + " · 复习页 · " + content,
        }
        clip = room.slots["DY-B"].releases["DY-B"] if code == lessons.VIDEO else None
        if clip:
            assert clip.complete
            data.update(clip_digest=clip.digest, duration_ms=clip.duration_ms)
        ref = desk.document(c, room, version, "lesson", 1, data, module="03")
        args = {
            "org": room.org,
            "v": version,
            "loc": loc,
            "asset": asset,
            "grant": grant,
            "n": page,
            "file": ref,
            "hash": clip.digest if clip else desk.fingerprint(data),
            "duration": clip.duration_ms if clip else None,
            "audience": audience,
            "source": actor.proof(c, "class_source", asset, str(ref)),
            "registered": actor.proof(c, "class_registration", version, str(ref)),
        }
        c.execute(text("INSERT INTO asset VALUES(:asset,:org,:source)"), args)
        if page:
            c.execute(
                text(
                    """INSERT INTO asset_version VALUES(:v,:asset,1,:file,:hash,'page',NULL,130,:registered)"""
                ),
                args,
            )
            c.execute(text("INSERT INTO location VALUES(:loc,:v,1,'page',NULL,NULL,NULL,:n,:file)"), args)
        else:
            c.execute(
                text(
                    "INSERT INTO asset_version VALUES(:v,:asset,1,:file,:hash,'mp4',:duration,NULL,:registered)"
                ),
                args,
            )
            c.execute(text("INSERT INTO location VALUES(:loc,:v,1,'media',1,0,:duration,NULL,NULL)"), args)
        c.execute(text("INSERT INTO permit_scope VALUES(:grant,:v,'teaching',:audience,NULL)"), args)
        scope = Scope(room.org, version, "teaching", audience)
        decide(
            c,
            scope,
            expected=0,
            allow=True,
            person=actor.person,
            reason=actor.proof(c, "permit_reason", grant, str(ref)),
        )
        result[code] = academy.Lesson(scope, grant, loc, ref, clip.video if clip else None)
    return result


def share(c, room, d):
    """In this fixture only, XHS-A actually adopts the very same location with its own public permit."""
    item = room.academy.lessons[lessons.ORIGINAL]
    v = item.scope.version
    _, processing = permit(c, d, v, "processing")
    slot = room.slots["XHS-A"]
    packet = slot.packet
    public, scope = uuid4(), replace(slot.scope, version=v)
    c.execute(
        text("INSERT INTO permit_scope VALUES(:s,:v,'admissions',:who,NULL)"),
        {"s": public, "v": v, "who": scope.audience},
    )
    digest = c.scalar(text("SELECT digest FROM asset_version WHERE id=:v"), {"v": v})
    card = replace(
        packet,
        title="课程讲义第 128 页",
        scope=scope,
        target=Permit(public, 1),
        processing=processing,
        digest=digest,
    )
    releases = {
        key: replace(r, locations=(item.location,), label="课程讲义 · 第 128 页")
        for key, r in slot.releases.items()
    }
    new_slot = replace(slot, packet=card, scope=scope, permit=card.target, releases=releases)
    assignments = dict(room.assignments)
    for account, (k, role, targets) in assignments.items():
        if role in ("manager", "teacher"):
            assignments[account] = (
                k,
                role,
                targets | {v} | ({room.academy.id} if role == "manager" else set()),
            )
    return replace(
        room,
        assignments=assignments,
        sources={**room.sources, v: card},
        slots={**room.slots, "XHS-A": new_slot},
    )


def configure(c, room, tokens, d, *, shared_lecture=True):
    local(c)
    assignments = dict(room.assignments)
    roster = {}
    class_id, other = uuid4(), uuid4()
    for uid in (class_id, other):
        c.execute(
            text("INSERT INTO scope_object VALUES(:id,:org,'class',:stable)"),
            {"id": uid, "org": room.org, "stable": str(uid)},
        )
    for name in (*STAFF, *PEOPLE):
        account, scope, tokens[name] = login(c, d)
        role = "learner" if name in PEOPLE else name
        assignments[account] = (scope, role, frozenset([class_id]))
        person = c.scalar(text("SELECT person_id FROM account WHERE id=:id"), {"id": account})
        if name == "instructor":
            actor = Operator(room.org, person, role, frozenset([class_id]), room.environment, issuer="05")
        if name in PEOPLE:
            st = academy.Student(person, PEOPLE[name], membership(c, room, actor, person, class_id), uuid4())
            roster[person] = st
            register(c, room, actor, st, class_id)
            if name == "alice":
                membership(c, room, actor, person, other)
    bank, practice = contents(c, room, actor, class_id)
    resources = files(c, room, actor, class_id)
    group = academy.Classroom(class_id, uuid4(), roster, resources, bank, practice)
    room = replace(room, academy=group, assignments=assignments)
    for code in resources:
        if code != lessons.REVISED:
            lessons.review(c, room, actor, code, True, 1, "合成知识卡与课内使用范围已经核准")
    lessons.solution(c, room, actor, lessons.ORIGINAL, 1)
    if shared_lecture:
        room = share(c, room, d)
    else:
        # In a combined rehearsal the public page and the class handout stay distinct.
        for account, (scope, role, targets) in assignments.items():
            if role == "manager":
                assignments[account] = (scope, role, targets | {class_id})
    return room, tokens, d
