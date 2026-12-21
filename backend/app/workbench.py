"""Cross-project read model. No copy of workflow outcomes and no retry side effects."""

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from . import course_jobs
from .desk import snapshot, visible
from .retrieval import Insufficient


def original(c, desk, actor, account, key):
    for notice in desk.notices:
        job = notice.job
        t = job.task
        if (t.task, t.account, t.person, t.org) != (key, account, actor.person, actor.org):
            continue
        try:
            state = course_jobs.status(c, job, notice.recovery)
        except Insufficient:
            return None
        if state.environment_ref != desk.environment:
            return None
        return {
            "source": "media",
            "target": key,
            "label": notice.label,
            "revision": state.revision,
            "action": {"failed": "retry", "unknown": "lookup"}.get(state.status),
            "role": "video_editor",
            "state": state.status,
            "exception": state.status in ("unknown", "failed"),
        }
    return None


def media(c, desk, actor, account):
    # Duplicate notifications are hints. Look up the latest accepted task once per identifier.
    keys = {n.job.task.task for n in desk.notices if n.job.task.account == account}
    items = []
    for key in sorted(keys):
        record = original(c, desk, actor, account, key)
        if record and record["action"]:
            items.append(record)
    return items


def content(c, desk, actor):
    items = []
    messages = []
    signed = published = total = 0
    for label, slot in sorted(desk.slots.items(), key=lambda pair: pair[1].permit.scope):
        if slot.work not in actor.assigned or not visible(c, slot):
            continue
        row = snapshot(c, desk, slot)
        state = row["state"]
        if state == "blocked":
            continue
        total += 1
        signed += state in ("signed", "unknown", "confirmed")
        published += state == "confirmed"
        if actor.role == "editor":
            action = {
                "needs_input": "supplement",
                "brief": "prepare",
                "draft": "edit",
                "returned": "correct",
            }.get(state)
            if state == "unknown":
                messages.append({"label": label, "target": slot.work, "state": state})
        else:
            action = {"review": "review", "signed": "deliver", "unknown": "check"}.get(state)
            if action and c.scalar(
                text("""
                SELECT 1 FROM edition_maker WHERE edition_id=:id AND person_id=:person
            """),
                {"id": row["edition"], "person": actor.person},
            ):
                continue
        if action:
            items.append(
                {
                    "source": "content",
                    "target": slot.work,
                    "label": label,
                    "revision": row["revision"],
                    "action": action,
                    "role": actor.role,
                    "state": state,
                    "exception": state == "unknown",
                    "note": row.get("note"),
                }
            )
    return items, messages, {"total": total, "signed": signed, "published": published}


def read(c, desk, actor, account):
    gaps = []
    items = []
    messages = []
    overview = None
    for source in ("content", "media"):
        # A lock/statement timeout aborts only this source's savepoint.
        # Never turn a lost connection, invalid session or query defect into an empty home.
        try:
            with c.begin_nested():
                c.execute(text("SET LOCAL lock_timeout='400ms'"))
                c.execute(text("SET LOCAL statement_timeout='900ms'"))
                if source == "content":
                    rows, notes, counts = content(c, desk, actor)
                else:
                    rows = media(c, desk, actor, account)
                c.execute(text("SET LOCAL statement_timeout='4s'"))
                c.execute(text("SET LOCAL lock_timeout='2s'"))
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) not in ("55P03", "57014"):
                raise
            gaps.append(source)
            continue
        if source == "content":
            messages, overview = notes, counts
        items.extend(rows)
    unique = {(v["source"], v["target"], v["revision"], v["action"], v["role"]): v for v in items}
    return {
        "role": actor.role,
        "items": list(unique.values()),
        "count": len(unique),
        "exceptions": sum(v["exception"] for v in unique.values()),
        "messages": messages,
        "overview": overview,
        "gaps": gaps,
        "complete": not gaps,
    }
