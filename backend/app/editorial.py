"""Review rules for the fixed two-pulse exercise. No free-form inference or publication."""

import re
import unicodedata
from uuid import uuid4

from sqlalchemy import text

from . import desk, progress
from .media_review import CHANNELS, plateau

ANGLES = {
    "XHS-A": ("错图复盘", "先别翻答案，想想短框完全进入后会发生什么"),
    "XHS-B": ("四点图卡", "画平顶之前，先在横轴标出四个时刻"),
    "DY-A": ("暂停猜图", "选尖顶还是平顶？先别看答案"),
    "DY-B": ("一处改题", "改动一个宽度，为什么顶端变平了？"),
    "WX-A": ("复习过程", "第二遍还画错，先试试遮住标准答案"),
    "WX-B": ("练习安排", "用三次短练习拆开卷积画图的难点"),
    "ZH-A": ("分段推导", "怎样由交集长度推出卷积的分段式？"),
    "ZH-B": ("反例论证", "用一个不等宽反例检查三角形结论"),
    "BL-A": ("暂停跟算", "跟着横轴移动，暂停算出每次重叠"),
    "BL-B": ("逐帧板书", "从翻转到求交，一步步核对两个端点"),
}
METHOD = "KB01-稿件规则回放-v1"


def normalized(value):
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", value)).casefold()


def assessment(c, room, slot, label, row, *, source=None):
    release = slot.releases[row["content"]["release"]]
    data = row["content"]
    issues = []

    def mark(field, code, advice):
        issues.append({"field": field, "code": code, "advice": advice, "location": release.label})

    for field in blocked_fields(c, room, slot, row):
        mark(field, "evaluation", "该字段沿用已暂停或旧版的候选。请改写后重新送审。")
    caption = normalized(data.get("subtitle", ""))
    if not release.complete or (
        release.subtitle and not re.search(r"(?<!不)等宽|宽度相同|宽度相等", caption)
    ):
        mark("subtitle", "condition", "补回等宽限定和对应原声、板书，核对完整横轴并重新合成。")
    if data.get("subtitle") != release.subtitle:
        mark("subtitle", "render", "字幕与已核成片不一致，重新合成或恢复成片字幕。")
    for field, value in data.items():
        if field == "release":
            continue
        cleaned = normalized(value)
        if re.search(
            r"真实(?:学员|考生|案例|见证)|学员亲测|亲身经历|包过|保过|百分百上岸|提分\d+分", cleaned
        ):
            mark(field, "testimonial", "缺少获准的见证依据。使用明确标注的模拟情境，删除效果承诺。")
        if value != slot.initial.get(field) and re.search(
            r"不等宽.{0,8}(?:是|为|得到)三角形|(?:必然|总是|一定)是三角形|无论.{0,8}都(?:是|为)三角形",
            cleaned,
        ):
            mark(field, "contradiction", "核对等宽条件。宽 1 和 3 时应有平顶，不能推断任意矩形均为三角形。")
        if re.search(r"第\d+页", cleaned):
            selected = {str(i) for i in release.locations}
            allowed = {
                str(loc["page"])
                for loc in (source or desk.sourcing.source_for(c, slot, row))["locations"]
                if loc["id"] in selected and "page" in loc
            }
            if not set(re.findall(r"第(\d+)页", cleaned)) <= allowed:
                mark(field, "citation", "页码不在本稿引用清单，请回查获准原页。")
    content = normalized(data["copy"])
    peers = c.execute(
        text("""SELECT b.body->>'copy' FROM work w
        JOIN draft_version d ON d.work_id=w.id AND d.revision=w.revision
        JOIN desk_document b ON b.version_id=d.body_ref
        JOIN version_ref v ON v.id=d.body_ref AND v.org_id=:org
        WHERE w.plan_ref=:plan AND w.id<>:current AND w.channel=:channel"""),
        {"plan": room.plan, "org": room.org, "current": slot.work, "channel": row["channel"]},
    )
    if not content or any(content == normalized(peer[0] or "") for peer in peers):
        mark("copy", "duplicate", "同渠道正文相同或没有有效内容。改用另一视角，重写开头和论证步骤。")
    return {
        "source": str(slot.scope.version),
        "angle": ANGLES[label][0],
        "opening": data["copy"].splitlines()[0][:90],
        "issues": issues,
        "locations": [str(v) for v in release.locations],
        "method": METHOD,
    }


def fields(slot, label, row):
    # The fixed candidate is derived solely from this work, its authorized facts and its approved channel format.
    channel = CHANNELS["BILI" if row["channel"] == "BL" else row["channel"]]
    body = row["content"]
    release = slot.releases[body["release"]]
    left, right = plateau(1, 3)
    desk.require(slot.packet.fact.topic == "连续矩形卷积" and (left, right) == (1, 3))
    page = body["copy"].split("\n\n")
    page[0] = ANGLES[label][1] + "\n" + slot.packet.fact.counterexample + "。"
    candidate = {"title": ANGLES[label][1], "action": channel[3], "copy": "\n\n".join(page)}
    if release.subtitle:
        subtitle = release.subtitle
        if body.get("subtitle") == subtitle:
            subtitle = subtitle.replace(
                "这两个矩形必须等宽，结果才是三角形。", "两个矩形等宽，卷积结果才是三角形。"
            )
        candidate["subtitle"] = subtitle
    return {k: v for k, v in candidate.items() if body.get(k) != v and len(v) <= 5000}


def blocked_fields(c, room, slot, row):
    if not room.evaluation or not row.get("draft"):
        return []
    epoch = suggestion_epoch(c, room)
    adopted = c.execute(
        text("""SELECT a.field_key,d.body,v.digest FROM field_adoption a
        JOIN desk_document d ON d.version_id=a.suggestion_id
        JOIN version_ref v ON v.id=a.suggestion_id AND v.org_id=:org
        WHERE a.work_id=:work AND a.draft_id=:draft"""),
        {"work": slot.work, "draft": row["draft"], "org": room.org},
    ).all()
    return [
        r.field_key
        for r in adopted
        if epoch is None
        or r.body.get("epoch", 0) != epoch
        or desk.fingerprint(r.body) != r.digest
        or r.body.get("fields", {}).get(r.field_key) != row["content"].get(r.field_key)
    ]


def suggestion_epoch(c, room):
    if not room.evaluation:
        return 0
    from .evaluation import gate

    current = gate(c, room)
    return None if current["paused"] else current["epoch"]


def suggest(c, room, actor, slot, label, row):
    epoch = suggestion_epoch(c, room)
    desk.require(epoch is not None)
    desk.require(slot.packet and row["state"] in ("draft", "returned") and row["draft"])
    try:
        changes = fields(slot, label, row)
    except TimeoutError:
        # Local, read-only rules failed. Never infer that an external call may be retried.
        return row["draft"], row["revision"], "manual"
    desk.require(changes)
    payload = {
        "epoch": epoch,
        "fields": changes,
        "binding": row["brief"]["binding"],
        "brief": str(row["brief_id"]),
        "draft": str(row["draft"]),
        "version": str(slot.scope.version),
        "baseline": desk.selection_digest(slot, row["content"]),
        "method": METHOD,
        "locations": [str(x) for x in slot.releases[row["content"]["release"]].locations],
    }
    uid = desk.document(c, room, uuid4(), "field_candidate", 1, payload, module="04")
    c.execute(
        text("INSERT INTO editorial_suggestion VALUES(:id,:work,:draft,:maker,clock_timestamp())"),
        {"id": uid, "work": slot.work, "draft": row["draft"], "maker": actor.person},
    )
    return uid, row["revision"], "suggested"


def offer(c, room, slot, row):
    epoch = suggestion_epoch(c, room)
    if epoch is None:
        return None
    found = c.execute(
        text("""SELECT s.id,s.draft_id,v.digest,d.body FROM editorial_suggestion s
        JOIN desk_document d ON d.version_id=s.id JOIN version_ref v ON v.id=s.id
        WHERE s.work_id=:work AND v.org_id=:org AND v.kind='field_candidate' AND v.owner_module='04'
        ORDER BY s.recorded_at DESC,s.id DESC LIMIT 1"""),
        {"work": slot.work, "org": room.org},
    ).one_or_none()
    if not found or found.digest != desk.fingerprint(found.body):
        return None
    payload = found.body
    if (
        payload.get("epoch", 0) != epoch
        or payload["binding"] != row["brief"]["binding"]
        or payload["version"] != str(slot.scope.version)
        or payload["brief"] != str(row["brief_id"])
        or payload["draft"] != str(found.draft_id)
    ):
        return None
    editable = bool(
        row["state"] in ("draft", "returned")
        and found.draft_id == row["draft"]
        and payload["baseline"] == desk.selection_digest(slot, row["content"])
        and payload["method"] == METHOD
    )
    return {
        "id": found.id,
        "fields": payload["fields"],
        "method": payload["method"],
        "editable": editable,
        "locations": payload["locations"],
    }


def adopt(c, room, actor, slot, row, body):
    desk.require(slot.packet and row.get("draft"))
    offered = offer(c, room, slot, row)
    desk.require(offered and offered["editable"] and offered["id"] == body["suggestion"])
    selected = body["fields"]
    desk.require(len(selected) == len(set(selected)) and set(selected) <= offered["fields"].keys())
    result = desk.save(c, room, actor, slot, row, {key: offered["fields"][key] for key in selected})
    c.execute(
        text("""INSERT INTO field_adoption VALUES(:work,:sid,:draft,:field)"""),
        [
            {"work": slot.work, "sid": body["suggestion"], "draft": result[0], "field": key}
            for key in selected
        ],
    )
    return result


def activity(c, room, slot, row):
    paused = suggestion_epoch(c, room) is None
    latest = offer(c, room, slot, row)
    hint = progress.mark(slot.work, row["revision"], row["state"], latest and latest["id"], paused)
    return hint, latest, paused


def details(c, room, slot, label, row, editor, *, source=None):
    extra = {"assessment": assessment(c, room, slot, label, row, source=source)}
    if editor:
        hint, latest, paused = activity(c, room, slot, row)
        extra["progress"] = hint["cursor"]
        if room.evaluation:
            extra["suggestions_paused"] = paused
        extra["suggestion"] = {k: latest[k] for k in ("id", "editable", "method")} if latest else None
    extra["adopted"] = list(
        c.scalars(
            text("""SELECT field_key FROM field_adoption
                         WHERE draft_id=:draft ORDER BY field_key"""),
            {"draft": row["draft"]},
        )
    )
    return extra
