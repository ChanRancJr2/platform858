"""Scope-specific stops, actual adoption, and manual follow-up for simulated deliveries."""

from dataclasses import replace
from uuid import UUID, uuid4

from sqlalchemy import text

from . import campaign, desk, impact, sourcing
from .delivery_review import observations
from .materials import current, decide


def manages(c, room, actor, version):
    packet = room.sources.get(version)
    return bool(
        packet
        and actor.role == "manager"
        and version in actor.assigned
        and packet.scope.org == actor.org
        and current(c, packet.internal()) == packet.processing
    )


def stop(c, room, actor, version, body):
    desk.require(manages(c, room, actor, version))
    packet = room.sources[version]
    scope = packet.target.scope
    desk.require(
        packet.target.rev == body["expected_revision"]
        and packet.target == current(c, packet.scope)
        and body["binding"] == desk.fingerprint(sourcing.packet_body(c, packet))
    )
    ref = desk.document(
        c,
        room,
        scope,
        "stop_reason",
        packet.target.rev + 1,
        {"version": str(version), "binding": body["binding"], "reason": body["reason"]},
        module="03",
    )
    # This is one transaction. No external withdrawal calls while the permit scope is locked.
    result = decide(
        c,
        packet.scope,
        expected=packet.target.rev,
        allow=False,
        person=actor.person,
        reason=actor.proof(c, "permit_reason", scope, str(ref)),
        scan=actor.proof(c, "suspension_scan", scope, desk.fingerprint([str(ref), str(room.plan)])),
    )
    s = c.scalar(
        text("SELECT id FROM suspension WHERE scope_id=:scope AND rev=:rev"),
        {"scope": scope, "rev": result.rev},
    )
    desk.require(s and result.scope == scope)
    return s, result.rev, "stopped"


def suspension(c, packet):
    return c.execute(
        text("""SELECT s.id,s.rev,d.valid_from FROM suspension s
        JOIN permit_decision d ON d.scope_id=s.scope_id AND d.rev=s.rev
        WHERE s.scope_id=:scope AND s.rev>:revision AND NOT d.is_allowed ORDER BY s.rev LIMIT 1"""),
        {"scope": packet.target.scope, "revision": packet.target.rev},
    ).one_or_none()


def _work(room, work):
    return next(((label, slot) for label, slot in room.slots.items() if slot.work == work), (None, None))


def _pending(c, room, delivery):
    return c.execute(
        text("""SELECT e.id,e.occurred_at,e.digest,e.recorded_at FROM evidence e
        WHERE e.org_id=:org AND e.environment_ref=:env AND e.object_ref=:id AND e.issuer='simulation'
        AND e.kind='simulated_channel_receipt' AND NOT EXISTS(
          SELECT 1 FROM delivery_observation o WHERE o.delivery_id=:id AND o.source_key='simulation'
            AND o.message_key=e.id::text)
        ORDER BY e.recorded_at,e.id LIMIT 1"""),
        {"org": room.org, "env": room.environment, "id": delivery},
    ).one_or_none()


def _ack(c, room, delivery):
    return c.scalar(
        text("""SELECT e.id FROM evidence e JOIN withdrawal w ON w.delivery_id=e.object_ref
        WHERE e.org_id=:org AND e.environment_ref=:env AND e.object_ref=:id AND e.issuer='simulation'
          AND e.kind='withdraw_receipt' AND e.digest=w.request_ref::text AND w.receipt_ref IS NULL
        ORDER BY e.recorded_at,e.id LIMIT 1"""),
        {"org": room.org, "env": room.environment, "id": delivery},
    )


def _event(c, room, row):
    history = observations(c, room, row.delivery)
    args = {"org": room.org, "delivery": row.delivery}
    incident = c.scalar(
        text("""SELECT 1 FROM evidence WHERE object_ref=:delivery AND org_id=:org
                AND kind='delivery_after_stop'"""),
        args,
    )
    record = c.execute(
        text("""SELECT w.request_ref,w.receipt_ref,req.recorded_at sent,ack.recorded_at received
        FROM withdrawal w JOIN evidence req ON req.id=w.request_ref AND req.org_id=:org
        LEFT JOIN evidence ack ON ack.id=w.receipt_ref AND ack.org_id=:org
        WHERE w.delivery_id=:delivery"""),
        args,
    ).one_or_none()
    pending = _pending(c, room, row.delivery)
    accepted = any(item.verdict == "matched" and item.occurred_at is not None for item in history)
    state = (
        "withdrawn"
        if record and record.received
        else "requested"
        if record
        else "withdraw"
        if accepted
        else "investigate"
    )
    return {
        "delivery": row.delivery,
        "submission": row.submission,
        "edition": row.edition,
        "channel": row.channel,
        "history": history,
        "state": state,
        "incident": bool(incident),
        "observation": pending.id if pending else None,
        "ack": _ack(c, room, row.delivery) if record else None,
        "requested": record.sent if record else None,
        "received": record.received if record else None,
    }


def rows(c, room, actor, packet, s):
    """Even incomplete submission lists are traced through actual_use's target."""
    impact_set = impact.affected(c, room.org, s.id)
    targets = impact_set["targets"]
    result = []
    if targets:
        records = c.execute(
            text("""SELECT DISTINCT w.id AS work,v.revision,t.id AS target,
            d.id AS delivery,d.submission_id submission,d.edition_id edition,d.channel
            FROM use_target t LEFT JOIN draft_version v ON v.id=t.draft_version_id
            LEFT JOIN media_version m ON m.id=t.media_version_id
            LEFT JOIN media_product p ON p.id=m.product_id
            JOIN work w ON w.id=coalesce(v.work_id,p.work_id)
            LEFT JOIN edition e ON (e.draft_id=v.id OR e.media_id=m.id) AND e.work_id=w.id
            LEFT JOIN delivery d ON d.edition_id=e.id AND d.non_delivery_ref IS NULL
            WHERE t.id=ANY(:targets) AND w.plan_ref=:plan ORDER BY w.id,t.id"""),
            {"targets": targets, "plan": room.plan},
        ).all()
        grouped = {}
        for row in records:
            label, slot = _work(room, row.work)
            if not slot or (actor.role == "reviewer" and row.work not in actor.assigned):
                continue
            group = grouped.setdefault(
                row.work,
                {
                    "work": row.work,
                    "label": label,
                    "stopped_at": s.valid_from,
                    "suspension": s.id,
                    "targets": set(),
                    "revisions": set(),
                    "events": {},
                },
            )
            group["targets"].add(row.target)
            if row.revision:
                group["revisions"].add(row.revision)
            if (
                row.delivery
                and row.delivery in impact_set["deliveries"]
                and row.delivery not in group["events"]
            ):
                group["events"][row.delivery] = _event(c, room, row)
        for group in grouped.values():
            result.append(
                {
                    **group,
                    "targets": len(group["targets"]),
                    "revisions": sorted(group["revisions"]),
                    "events": list(group["events"].values()),
                }
            )
    return sorted(result, key=lambda v: v["label"]), impact_set


def listing(c, room, actor):
    desk.require(actor.role in ("manager", "reviewer"))
    sources = []
    for version, packet in sorted(room.sources.items(), key=lambda v: v[1].target.scope):
        if actor.org != packet.scope.org:
            continue
        if actor.role == "manager":
            if not manages(c, room, actor, version):
                continue
        elif not any(x.work in actor.assigned and x.scope == packet.scope for x in room.slots.values()):
            continue
        s = suspension(c, packet)
        if not s:
            if actor.role == "manager" and packet.target == current(c, packet.scope):
                sources.append(
                    {
                        "version": version,
                        "title": packet.title,
                        "rev": packet.target.rev,
                        "works": [],
                        "binding": desk.fingerprint(sourcing.packet_body(c, packet)),
                        "state": "active",
                    }
                )
            continue
        items, impact_set = rows(c, room, actor, packet, s)
        if actor.role == "reviewer" and not items:
            continue
        unfinished = sum(
            e["state"] != "withdrawn" or bool(e["observation"]) for w in items for e in w["events"]
        )
        entry = {
            "version": version,
            "title": packet.title,
            "rev": s.rev,
            "stopped_at": s.valid_from,
            "state": "stopped",
            "works": items,
            "pending": unfinished,
        }
        if actor.role == "manager":
            gaps = len(impact_set["submission_gaps"])
            entry.update(
                uses=len(impact_set["uses"]),
                gaps=gaps,
                outside=len(impact_set["targets"]) - sum(w["targets"] for w in items),
            )
        sources.append(entry)
    return {"role": actor.role, "sources": sorted(sources, key=lambda v: v["title"])}


def can_work(c, room, actor, work):
    _, slot = _work(room, work)
    return bool(
        actor.role == "reviewer"
        and work in actor.assigned
        and slot
        and slot.packet
        and slot.scope.org == actor.org
        and suspension(c, slot.packet)
    )


def follow(c, room, actor, work, action, body):
    desk.require(can_work(c, room, actor, work))
    _, slot = _work(room, work)
    s = suspension(c, slot.packet)
    desk.require(s and s.id == body["suspension"])
    delivery = body["delivery"]
    found = c.scalar(
        text("""SELECT d.id FROM delivery d JOIN edition e ON e.id=d.edition_id
        JOIN work w ON w.id=e.work_id WHERE d.id=:delivery AND w.id=:work AND w.plan_ref=:plan
        FOR UPDATE OF d"""),
        {"delivery": delivery, "work": work, "plan": room.plan},
    )
    desk.require(found)
    items, _ = rows(c, room, actor, slot.packet, s)
    event = next(
        (e for w in items if w["work"] == work for e in w["events"] if e["delivery"] == delivery), None
    )
    desk.require(event and event["submission"] == body["submission"])
    if action == "verify":
        evidence = _pending(c, room, delivery)
        desk.require(evidence and evidence.id == body["evidence"])
        parts = evidence.digest.split("|")
        desk.require(len(parts) == 3)
        try:
            edition = UUID(parts[1])
        except ValueError:
            raise desk.InvalidRecord("wrong receipt") from None
        sid = event["submission"]
        status = campaign.reconcile(
            c,
            replace(actor, assigned=frozenset([sid])),
            sid,
            delivery,
            str(evidence.id),
            parts[0],
            edition,
            parts[2],
            evidence.occurred_at,
        )
        desk.require(status in ("withdraw", "incident", "investigate", "mismatch", "duplicate"))
    elif action == "withdraw":
        desk.require(event["state"] == "withdraw" and body["evidence"] is None)
        desk.require(
            impact.request_withdrawal(
                c, room.org, s.id, delivery, actor.proof(c, "withdraw_request", delivery, str(s.id))
            )
        )
        status = "requested"
    else:
        desk.require(
            action == "receipts"
            and event["state"] == "requested"
            and event["ack"]
            and event["ack"] == body["evidence"]
        )
        impact.record_receipt(c, room.org, delivery, event["ack"])
        return delivery, s.rev, "withdrawn"
    if event["state"] not in ("requested", "withdrawn") and status in ("withdraw", "incident", "requested"):
        # The local channel emits a separate acknowledgment. Never recreate it on an uncertain retry.
        c.execute(
            text("""INSERT INTO evidence SELECT :id,:org,:env,'simulation','withdraw_receipt',
            w.delivery_id,w.request_ref::text,clock_timestamp(),clock_timestamp() FROM withdrawal w
            WHERE w.delivery_id=:delivery AND w.receipt_ref IS NULL"""),
            {"id": uuid4(), "delivery": delivery, "org": room.org, "env": room.environment},
        )
    return delivery, s.rev, status
