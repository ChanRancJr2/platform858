"""Channel changes and original evidence. No external delivery adapter."""

from sqlalchemy import text

from . import desk


def choices(c, room, actor, label):
    slot = room.slots[label]
    if not slot.packet or actor.role != "editor":
        return []
    return [
        name
        for name, candidate in room.slots.items()
        if candidate.work in actor.assigned
        and name.split("-")[0] != label.split("-")[0]
        and candidate.packet == slot.packet
        and desk.visible(c, candidate)
        and desk.snapshot(c, room, candidate)["state"] == "new"
    ]


def redirect(c, room, actor, label, slot, row, body):
    """Retire one signed but unsent edition and open an empty channel-specific brief."""
    target = body["target"]
    desk.require(
        row["state"] == "signed"
        and body["approval"] == row["approval"]
        and body["submission"] == row["submission"]
        and body["edition"] == row["edition"]
    )
    desk.require(target in choices(c, room, actor, label))
    other = room.slots[target]
    actor.check(c, "editor", other.work)
    # Rebuild the brief from its explicit inputs, without signed content, drafts or signature.
    old = row["brief"]
    mode = old["mode"]
    fresh = {k: old[k] for k in ("audience", "stage", "question", "goal", "action")}
    if old.get("manual"):
        fresh["manual"] = old["manual"]
    fresh.update(
        slot=target,
        expected_revision=0,
        mode=mode,
        source=other.scope.version,
        attachments=[other.scope.version] if mode == "attachments" else None,
    )
    ref, _, state = desk.command(c, room, actor, other, target, "briefs", fresh)
    desk.require(state == "brief")
    # Also invalidate the old edition in campaign._submission (work revision = draft revision).
    next_rev = c.scalar(
        text("""UPDATE work SET revision=revision+1
        WHERE id=:work AND plan_ref=:plan AND revision=:rev RETURNING revision"""),
        {"work": slot.work, "plan": room.plan, "rev": row["revision"]},
    )
    desk.require(next_rev)
    desk.document(
        c,
        room,
        slot.work,
        "channel_change",
        next_rev,
        {
            "from": label,
            "to": target,
            "target": str(other.work),
            "brief": str(ref),
            "approval": str(row["approval"]),
            "edition": str(row["edition"]),
            "source": str(slot.scope.version),
            "reason": body["reason"],
        },
    )
    return other.work, next_rev, "redirected"


def redirected(c, room, slot, rev):
    row = c.execute(
        text("""SELECT v.digest,d.body FROM version_ref v JOIN desk_document d ON d.version_id=v.id
          WHERE v.kind='channel_change' AND v.owner_module='01' AND v.org_id=:org AND v.object_id=:work
            AND v.revision=:rev"""),
        {"org": room.org, "work": slot.work, "rev": rev},
    ).one_or_none()
    if not row:
        return None
    if desk.fingerprint(row.body) != row.digest:
        return {"state": "blocked", "revision": 0}
    name = row.body["to"]
    if (
        name not in room.slots
        or str(room.slots[name].work) != row.body["target"]
        or row.body["source"] != str(slot.scope.version)
    ):
        return {"state": "blocked", "revision": 0}
    return {
        "state": "redirected",
        "revision": rev,
        "destination": name,
        "channel": row.body["from"].split("-")[0],
    }


def observations(c, room, delivery):
    if not delivery:
        return []
    return (
        c.execute(
            text("""SELECT o.verdict,o.occurred_at,o.recorded_at,rc.recorded_at AS received_at,o.id
        FROM delivery_observation o JOIN evidence e ON e.id=o.proof_ref AND e.org_id=:org
        JOIN delivery d ON d.id=o.delivery_id JOIN edition f ON f.id=d.edition_id
        JOIN work w ON w.id=f.work_id AND w.plan_ref=:plan
        LEFT JOIN evidence rc ON rc.id::text=o.message_key AND rc.org_id=:org AND rc.object_ref=d.id
          AND rc.issuer='simulation' AND rc.kind='simulated_channel_receipt'
        WHERE d.id=:id AND e.object_ref=d.id AND e.kind='observation' AND o.source_key='simulation'
        ORDER BY o.recorded_at,o.id"""),
            {"org": room.org, "plan": room.plan, "id": delivery},
        )
        .mappings()
        .all()
    )
