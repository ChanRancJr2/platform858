"""W07/W08. Human decisions over registered, synthetic contact and issuer evidence."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import text

from . import desk, enrollment


@dataclass(frozen=True)
class Receipt:
    number: str
    cents: int
    when: datetime
    original: str | None = None


@dataclass(frozen=True)
class Applicant:
    case: UUID
    alias: str
    contacts: tuple[UUID, ...]
    sources: tuple[str, ...]
    receipts: tuple[Receipt, ...]


@dataclass(frozen=True)
class Market:
    term: UUID
    course: UUID
    issuer: UUID
    batch: dict[str, Applicant]
    publications: dict[str, datetime]
    first: datetime
    after: datetime
    cutoff: datetime
    series: UUID
    rule: UUID
    staff: dict[UUID, str]
    export_scope: UUID
    review: UUID

    def by_case(self, case):
        return next(((label, item) for label, item in self.batch.items() if item.case == case), (None, None))


def permit(c, room, actor, case, *, lock=False):
    m = room.market
    label, item = m.by_case(case)
    desk.require(item and case in actor.assigned and actor.org == room.org)
    args = {"org": room.org, "case": case, "term": m.term, "course": m.course}
    p = c.scalar(
        text(
            """SELECT prospect_id FROM enrollment_case WHERE id=:case AND org_id=:org
        AND term_id=:term AND course_id=:course"""
            + (" FOR UPDATE" if lock else "")
        ),
        args,
    )
    desk.require(p)
    return label, item, p


def scope(c, room, *, exclusive=False):
    """A freeze excludes writers; case updates for different applicants can proceed together."""
    m = room.market
    lock = " FOR UPDATE" if exclusive else " FOR SHARE"
    desk.require(
        c.scalar(
            text("SELECT id FROM scope_object WHERE org_id=:org AND id=:id AND kind='term'" + lock),
            {"id": m.term, "org": room.org},
        )
    )


def records(c, room, kind, owner):
    rows = c.execute(
        text("""SELECT v.id,v.revision,v.digest,d.body,v.recorded_at FROM version_ref v
         JOIN desk_document d ON d.version_id=v.id
         WHERE v.org_id=:org AND v.kind=:kind AND v.object_id=:owner
         AND v.source_group=(SELECT source_group FROM version_ref WHERE id=:plan AND org_id=:org)
         ORDER BY v.revision"""),
        {"org": room.org, "kind": kind, "owner": owner, "plan": room.plan},
    ).all()
    desk.require(all(r.digest == desk.fingerprint(r.body) for r in rows))
    return rows


def latest(c, room, kind, owner):
    rows = records(c, room, kind, owner)
    return rows[-1] if rows else None


def annotate(c, room, actor, kind, owner, body):
    last = latest(c, room, kind, owner)
    rev = last.revision + 1 if last else 1
    uid = desk.document(c, room, owner, kind, rev, dict(body, author=str(actor.person)))
    return uid, rev


def _authority(c, room, case, person, account, duty):
    """Lock and bind the exact account, role, group and their decisions, not another login."""
    assignment = room.assignments.get(account)
    if not assignment or assignment[1] != duty or case not in assignment[2]:
        return None
    args = {"org": room.org, "p": person, "account": account, "role": assignment[0], "grp": room.group}
    scopes = c.scalars(
        text("""SELECT i.id FROM identity_scope i JOIN account a ON a.id=:account
        WHERE a.org_id=:org AND a.person_id=:p AND i.person_id=:p AND
          ((i.account_id=a.id AND (i.kind='account' OR i.kind='role' AND i.scope_key=:role))
          OR (i.kind='member' AND i.scope_key=:grp))
        ORDER BY i.id FOR SHARE OF i"""),
        args,
    ).all()
    if len(scopes) != 3:
        return None
    controls = c.execute(
        text("""SELECT i.id, i.current_rev FROM identity_scope i JOIN identity_decision d
        ON (i.id,i.current_rev)=(d.scope_id,d.rev)
        WHERE i.id=ANY(:scopes) AND d.allowed AND d.valid_from<=statement_timestamp()
          AND (d.valid_until IS NULL OR statement_timestamp()<d.valid_until) ORDER BY i.id"""),
        {"scopes": scopes},
    ).all()
    if len(controls) != 3:
        return None
    return {"account": str(account), "controls": [[str(i), rev] for i, rev in controls]}


def _staff(c, room, case, person):
    return any(_authority(c, room, case, person, a, "admissions") for a in sorted(room.assignments))


def _still_authorized(c, room, case, record):
    stamp = record.body.get("authority")
    if not stamp:
        return False
    duty = "coordinator" if record.body.get("reassign") else "admissions"
    return stamp == _authority(c, room, case, UUID(record.body["author"]), UUID(stamp["account"]), duty)


def contacts(c, room):
    m = room.market
    ids = [k for item in m.batch.values() for k in item.contacts]
    records = c.execute(
        text("""SELECT t.id,t.channel,t.occurred_at,t.work_id,e.digest AS proof,coalesce(l.revision,0) revision,
            a.id AS owner,l.consultation_id AS consultation
        FROM contact t JOIN evidence e ON e.id=t.basis_ref AND e.org_id=:org
          AND e.object_ref=t.id AND e.kind='contact' AND e.environment_ref=:env
        LEFT JOIN LATERAL (SELECT * FROM contact_link WHERE contact_id=t.id ORDER BY revision DESC LIMIT 1) l ON true
        LEFT JOIN enrollment_case a ON a.prospect_id=l.prospect_id AND l.active AND a.term_id=:term
          AND a.course_id=:course AND a.org_id=:org
        WHERE t.id=ANY(:ids) AND t.occurred_at>=:first AND t.occurred_at<:after
        ORDER BY t.occurred_at,t.id"""),
        {
            "ids": ids,
            "org": room.org,
            "term": m.term,
            "course": m.course,
            "env": room.environment,
            "first": m.first,
            "after": m.after,
        },
    ).all()
    desk.require(len(records) == len(ids) == len(set(ids)))
    rows = {r.id: r for r in records}
    for applicant in m.batch.values():
        for uid in applicant.contacts:
            row = rows[uid]
            desk.require(row.proof == desk.fingerprint([str(uid), row.channel, list(applicant.sources)]))
    return rows


def _consult(c, prospect, lock=False):
    return c.execute(
        text(
            "SELECT id,handler_id,revision FROM consultation WHERE prospect_id=:id"
            + (" FOR UPDATE" if lock else "")
        ),
        {"id": prospect},
    ).one_or_none()


def _link(c, actor, row, person, consultation, reason):
    revision = row.revision + 1
    evidence = actor.proof(c, "verified_contact", row.id, desk.fingerprint([str(person), reason, revision]))
    c.execute(
        text("INSERT INTO contact_link VALUES(:id,:rev,:p,:consult,true,:ev)"),
        {"id": row.id, "rev": revision, "p": person, "consult": consultation, "ev": evidence},
    )
    return row.id, revision


def identify(c, room, actor, case, data):
    scope(c, room)
    uid = data["contact"]
    source = next((a for a in room.market.batch.values() if uid in a.contacts), None)
    desk.require(source and source.case in actor.assigned)
    c.execute(text("SELECT id FROM contact WHERE id=:id FOR UPDATE"), {"id": uid})
    row = contacts(c, room)[uid]
    desk.require(row.revision == data["expected_revision"] and row.owner != case)
    # Correct a mistaken link without transferring the identity or any existing registration/payment.
    for target in sorted({case, row.owner} - {None}):
        _, _, person = permit(c, room, actor, target, lock=True)
        if case != source.case:
            desk.require(
                not c.scalar(
                    text("""SELECT 1 FROM case_decision WHERE case_id=:id
                UNION ALL SELECT 1 FROM voucher WHERE case_id=:id LIMIT 1"""),
                    {"id": target},
                )
            )
    # Only a correction returning to the independently verified subject can undo an earlier association.
    desk.require(not row.owner or case == source.case)
    _, item, person = permit(c, room, actor, case)
    desk.require(source.case == case or source.alias == item.alias)
    current = _consult(c, person)
    for name in source.sources:
        desk.require(published(c, room, name))
    key, rev = _link(c, actor, row, person, current.id if current else None, data["reason"])
    return key, rev, "corrected_link" if row.owner else "identified"


def published(c, room, label):
    slot = room.slots.get(label)
    return bool(
        slot
        and c.scalar(
            text("""SELECT 1 FROM work w JOIN edition e ON e.work_id=w.id
        JOIN delivery d ON d.edition_id=e.id JOIN delivery_confirmation f ON f.delivery_id=d.id
        JOIN version_ref v ON v.id=w.brief_ref AND v.org_id=:org
        WHERE w.plan_ref=:plan AND w.id=:work AND f.occurred_at<:cutoff"""),
            {"plan": room.plan, "work": slot.work, "org": room.org, "cutoff": room.market.cutoff},
        )
    )


def linked(c, room, item):
    rows = contacts(c, room)
    matches = [r for r in rows.values() if r.owner == item.case]
    desk.require(matches and set(item.contacts) == {r.id for r in matches})
    return matches


def _handover(c, room, case, consultation):
    last = latest(c, room, "handover_offer", consultation.id)
    if last and last.body["revision"] == consultation.revision and _still_authorized(c, room, case, last):
        return last
    return None


def consult(c, room, actor, case, kind, data, account):
    scope(c, room)
    _, item, p = permit(c, room, actor, case, lock=True)
    rows = linked(c, room, item)
    prior = _consult(c, p, lock=True)
    version = prior.revision if prior else 0
    desk.require(version == data["expected_revision"])
    if kind == "consult":
        desk.require(not prior)
        uid = uuid4()
        c.execute(
            text("INSERT INTO consultation VALUES(:id,:p,:actor,1)"),
            {"id": uid, "p": p, "actor": actor.person},
        )
        for row in rows:
            _link(c, actor, row, p, uid, "first consultation")
        annotate(c, room, actor, "manual_followup", uid, {"note": data["reason"], "revision": 1})
        return uid, 1, "consulted"
    desk.require(prior)
    if kind == "accept":
        offer = _handover(c, room, case, prior)
        desk.require(offer and data["offer"] == offer.id and prior.handler_id != actor.person)
        active = _staff(c, room, case, prior.handler_id)
        desk.require(active != offer.body["reassign"])
        receiver = replace(actor, assigned=frozenset([prior.id]))
        receipt = desk.fingerprint([str(offer.id), str(actor.person), data["reason"]])
        if active:
            rev = enrollment.transfer(
                c, replace(receiver, person=prior.handler_id), receiver, prior.id, version, receipt
            )
        else:
            # Approval was by the group lead after departure. Never impersonate the removed account.
            desk.require(offer.body["author"] != str(prior.handler_id))
            evidence = actor.proof(c, "reassignment", prior.id, receipt)
            args = {
                "id": prior.id,
                "person": actor.person,
                "old": prior.handler_id,
                "v": version,
                "proof": evidence,
            }
            rev = c.scalar(
                text("""UPDATE consultation SET handler_id=:person,revision=revision+1
                WHERE id=:id AND revision=:v AND handler_id=:old RETURNING revision"""),
                args,
            )
            desk.require(rev)
            c.execute(text("INSERT INTO handler_change VALUES(:id,:v+1,:old,:person,:proof)"), args)
        return prior.id, rev, "transferred"
    if kind in ("offer", "reassign"):
        reassign = kind == "reassign"
        desk.require(not reassign or not _staff(c, room, case, prior.handler_id))
        desk.require(reassign or prior.handler_id == actor.person)
        authority = _authority(c, room, case, actor.person, account, actor.role)
        desk.require(authority)
        old = _handover(c, room, case, prior)
        desk.require(not old or (not old.body["reassign"] and reassign))
        uid, rev = annotate(
            c,
            room,
            actor,
            "handover_offer",
            prior.id,
            {"revision": version, "reassign": reassign, "reason": data["reason"], "authority": authority},
        )
        return uid, rev, "offered"
    desk.require(kind == "note" and prior.handler_id == actor.person)
    uid, revision = annotate(
        c, room, actor, "manual_followup", prior.id, {"note": data["reason"], "revision": version}
    )
    return uid, revision, "noted"


def decision(c, case, kind):
    return c.execute(
        text("""SELECT id,revision,outcome,channel,work_id,actor_id,reviewer_id,recorded_at
        FROM case_decision WHERE case_id=:case AND kind=:kind ORDER BY revision DESC LIMIT 1"""),
        {"case": case, "kind": kind},
    ).one_or_none()


def choose(c, room, actor, case, action, data, account):
    scope(c, room)
    _, item, p = permit(c, room, actor, case, lock=True)
    kind = "enrollment" if action == "enroll" else "attribution"
    row = decision(c, case, kind)
    rev = row.revision if row else 0
    desk.require(rev == data["expected_revision"])
    reason = data["reason"]
    if action == "enroll":
        key = enrollment.confirm(c, actor, case, kind, desk.fingerprint([str(p), reason]))
        return key, 1, "enrolled"
    links = linked(c, room, item)
    works = [room.slots[label].work for label in item.sources]
    desk.require(all(published(c, room, name) for name in item.sources))
    if action == "attribute":
        desk.require(not row)
        note = {
            "contacts": [str(link.id) for link in links],
            "sources": [str(w) for w in works],
            "reason": reason,
        }
        ref, _ = annotate(c, room, actor, "source_evidence", case, note)
        key = enrollment.confirm(c, actor, case, kind, str(ref), sources=works)
        return key, 1, decision(c, case, kind).outcome
    desk.require(row)
    if action == "approve":
        proposal = latest(c, room, "source_proposal", case)
        desk.require(proposal and proposal.id == data["proposal"] and proposal.body["prior"] == str(row.id))
        author = UUID(proposal.body["author"])
        label = proposal.body["source"]
        desk.require(author != actor.person and _still_authorized(c, room, case, proposal) and published(c, room, label))
        # The request and its independent review each have a durable author. No impersonated browser session.
        proof, _ = annotate(
            c, room, actor, "source_ruling", case, {"request": str(proposal.id), "reason": reason}
        )
        key = enrollment.reattribute(
            c, replace(actor, person=author), case, rev, room.slots[label].work, str(proof), reviewer=actor
        )
        return key, rev + 1, "reassigned"
    label = data["source"]
    desk.require(label in item.sources and room.slots[label].work != row.work_id)
    basis = data["basis"]
    if action == "propose":
        desk.require(row.work_id and basis == "work")
        prior = latest(c, room, "source_proposal", case)
        desk.require(
            not prior
            or prior.body["prior"] != str(row.id)
            or not _still_authorized(c, room, case, prior)
        )
        authority = _authority(c, room, case, actor.person, account, actor.role)
        desk.require(authority)
        ref, seq = annotate(
            c, room, actor, "source_proposal", case,
            {"prior": str(row.id), "source": label, "reason": reason, "authority": authority},
        )
        return ref, seq, "proposed"
    desk.require(action == "resolve" and not row.work_id)
    channel = label.split("-")[0]
    desk.require(not row.channel or (basis == "work" and channel == row.channel))
    proof, seq = annotate(
        c,
        room,
        actor,
        "source_supplement",
        case,
        {"prior": str(row.id), "basis": basis, "source": label, "reason": reason},
    )
    if basis == "sequence":
        return proof, seq, "sequence"
    if basis == "channel":
        key = uuid4()
        ev = actor.proof(c, "attribution", case, str(proof))
        c.execute(
            text("""INSERT INTO case_decision VALUES(:key,:case,'attribution',:rev,'channel',
            :channel,NULL,:actor,NULL,:evidence,clock_timestamp())"""),
            {
                "key": key,
                "case": case,
                "rev": rev + 1,
                "channel": channel,
                "actor": actor.person,
                "evidence": ev,
            },
        )
        return key, rev + 1, "channel"
    key = enrollment.reattribute(c, actor, case, rev, room.slots[label].work, str(proof))
    return key, rev + 1, "attributed"


def account_rows(c, room, case):
    return c.execute(
        text("""SELECT v.id,v.original_no,v.cents,v.direction,v.original_id,l.occurred_at,l.id AS entry,l.recorded_at
       FROM voucher v JOIN ledger_entry l ON l.voucher_id=v.id AND l.action='accept'
       WHERE v.case_id=:case AND v.namespace_id=:issuer AND v.org_id=:org
         AND NOT EXISTS(SELECT 1 FROM ledger_entry r WHERE r.reverses=l.id)
       ORDER BY l.occurred_at,v.original_no"""),
        {"case": case, "issuer": room.market.issuer, "org": room.org},
    ).all()


def _conflicts(c, room, case):
    return c.execute(
        text("""SELECT z.id,z.original_actor,z.reviewer_id,z.report_id,v.original_no,v.cents,
                e.digest,r.reporter_id,z.resolution_ref
       FROM voucher_conflict z JOIN voucher v ON v.id=z.existing_id
       JOIN voucher_report r ON r.id=z.report_id JOIN evidence e ON e.id=r.evidence_ref
       WHERE v.case_id=:case AND v.org_id=:org AND v.namespace_id=:issuer AND e.org_id=:org
          AND e.object_ref=r.id AND e.kind='voucher_report' ORDER BY r.received_at"""),
        {"case": case, "org": room.org, "issuer": room.market.issuer},
    ).all()


def settle(c, room, actor, case, action, data):
    scope(c, room)
    issuer = room.market.issuer
    desk.require(
        c.scalar(
            text("SELECT id FROM scope_object WHERE id=:issuer AND org_id=:org AND kind='issuer' FOR UPDATE"),
            {"issuer": issuer, "org": room.org},
        )
    )
    _, item, _ = permit(c, room, actor, case, lock=True)
    if action == "resolve-conflict":
        conflict = next((x for x in _conflicts(c, room, case) if x.id == data["conflict"]), None)
        desk.require(
            conflict
            and not conflict.reviewer_id
            and actor.person not in (conflict.original_actor, conflict.reporter_id)
        )
        prior = next((r for r in item.receipts if r.number == conflict.original_no), None)
        desk.require(prior and prior.cents == conflict.cents)
        ref, _ = annotate(
            c,
            room,
            actor,
            "issuer_recheck",
            conflict.id,
            {"number": prior.number, "reason": data["reason"], "resolution": "retain_original"},
        )
        proof = actor.proof(c, "conflict_resolution", conflict.id, str(ref))
        changed = c.execute(
            text("""UPDATE voucher_conflict SET reviewer_id=:person,resolution_ref=:ref
              WHERE id=:id AND reviewer_id IS NULL"""),
            {"id": conflict.id, "person": actor.person, "ref": proof},
        )
        desk.require(changed.rowcount == 1)
        return conflict.id, 1, "retained"
    number = data["number"]
    slip = next((r for r in item.receipts if r.number == number), None)
    desk.require(slip and slip.when < room.market.cutoff)
    posted = {v.original_no: v for v in account_rows(c, room, case)}
    base = posted.get(slip.original)
    if slip.original:
        desk.require(base and base.direction == "in" and base.occurred_at <= slip.when)
    value = data["cents"]
    # A first payment must match the registered original. Conflicting repeats are kept but never reposted.
    desk.require(value == slip.cents or number in posted)
    if value != slip.cents:
        for existing in _conflicts(c, room, case):
            if existing.original_no != number or existing.reporter_id != actor.person:
                continue
            recorded = latest(c, room, "issuer_dispute", existing.id)
            if recorded and recorded.body["reported"] == value:
                return existing.id, 1, "retained" if existing.reviewer_id else "conflict"
    report = uuid4()
    status, key = enrollment.post(
        c, actor, case, issuer, number, value, slip.when, original=base.id if base else None, report_id=report
    )
    if status == "conflict":
        conflict = next((r for r in _conflicts(c, room, case) if r.report_id == report), None)
        desk.require(conflict)
        annotate(
            c,
            room,
            actor,
            "issuer_dispute",
            conflict.id,
            {"number": number, "reported": value, "original": slip.cents, "receipt": str(report)},
        )
        return conflict.id, 1, "conflict"
    return key, 1, "refunded" if slip.original and status == "accept" else status


def read(c, room, actor):
    sales = actor.role == "admissions"
    lead = actor.role == "coordinator"
    desk.require(sales or lead or actor.role == "cashier")
    scope(c, room)
    m = room.market
    items = []
    touched = contacts(c, room) if sales else {}
    names = {s.work: k for k, s in room.slots.items()}
    for name, a in m.batch.items():
        if a.case not in actor.assigned:
            continue
        _, _, person = permit(c, room, actor, a.case)
        prospect = _consult(c, person) if sales or lead else None
        entry = {"label": name, "case": a.case, "alias": a.alias}
        if sales or lead:
            eligible = bool(prospect and _staff(c, room, a.case, prospect.handler_id))
            offer = _handover(c, room, a.case, prospect) if prospect else None
            entry.update(
                revision=prospect.revision if prospect else 0,
                own=bool(prospect and prospect.handler_id == actor.person),
                handler=m.staff.get(prospect.handler_id, "原跟进人") if prospect else None,
                offer=offer.id if offer and (eligible != offer.body["reassign"]) else None,
                removed=bool(prospect and not eligible),
            )
            if lead:
                if entry["removed"]:
                    items.append(entry)
                continue
        ledger = {r.original_no: r for r in account_rows(c, room, a.case)}
        net = sum(r.cents if r.direction == "in" else -r.cents for r in ledger.values())
        entry.update(
            net=net,
            receipts=[
                {
                    "number": r.number,
                    "cents": r.cents,
                    "when": r.when,
                    "original": r.original,
                    "paid": r.number in ledger,
                    "ready": not r.original or r.original in ledger,
                }
                for r in a.receipts
            ],
        )
        if sales:
            attr = decision(c, a.case, "attribution")
            proposal = latest(c, room, "source_proposal", a.case)
            notes = records(c, room, "manual_followup", prospect.id) if prospect else []
            assigned = {r.id for r in touched.values() if r.owner == a.case}
            entry.update(
                contacts=[
                    {
                        "id": uid,
                        "channel": touched[uid].channel,
                        "when": touched[uid].occurred_at,
                        "owner": m.by_case(touched[uid].owner)[0],
                        "revision": touched[uid].revision,
                    }
                    for uid in a.contacts
                ],
                linked=bool(assigned and set(a.contacts) == assigned),
                notes=[
                    {
                        "note": r.body["note"],
                        "at": r.recorded_at,
                        "author": m.staff.get(UUID(r.body["author"]), "招生组"),
                    }
                    for r in notes
                ],
                sources=a.sources,
                ready=all(published(c, room, k) for k in a.sources),
                enrolled=bool(decision(c, a.case, "enrollment")),
                attribute=attr.outcome if attr else None,
                attr_revision=attr.revision if attr else 0,
                source=names.get(attr.work_id) if attr else None,
                channel=attr.channel if attr else None,
            )
            if (
                attr
                and proposal
                and proposal.body["prior"] == str(attr.id)
                and _still_authorized(c, room, a.case, proposal)
            ):
                entry["proposal"] = {
                    "id": proposal.id,
                    "source": proposal.body["source"],
                    "reason": proposal.body["reason"],
                    "mine": proposal.body["author"] == str(actor.person),
                }
        else:
            disputes = []
            for x in _conflicts(c, room, a.case):
                detail = latest(c, room, "issuer_dispute", x.id)
                if detail:
                    disputes.append(
                        {
                            "id": x.id,
                            "number": x.original_no,
                            "reported": detail.body["reported"],
                            "original": x.cents,
                            "complete": bool(x.reviewer_id),
                            "mine": actor.person in (x.original_actor, x.reporter_id),
                        }
                    )
            entry.update(disputes=disputes)
        items.append(entry)
    return {"role": actor.role, "items": items, "operator": m.staff.get(actor.person, "授权岗位")}
