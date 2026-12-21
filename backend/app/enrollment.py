"""First enrollment, attribution and verified voucher posting. Internal only."""

import re
from datetime import datetime
from hashlib import sha256
from uuid import uuid4

from sqlalchemy import text

from .impact import InvalidRecord


def _case(c, actor, case, role):
    actor.check(c, role, case)
    if not c.scalar(
        text("""
        SELECT id FROM p032_v1.enrollment_case WHERE org_id=:org AND id=:case FOR UPDATE
    """),
        dict(org=actor.org, case=case),
    ):
        raise InvalidRecord("unknown case")


def confirm(c, actor, case, kind, proof_digest, *, sources=()):
    """Only initial human decisions. Corrections require a separate review."""
    _case(c, actor, case, "admissions")
    if kind not in ("enrollment", "attribution") or (sources and kind != "attribution"):
        raise ValueError("case decision")
    args = dict(case=case, kind=kind, person=actor.person, org=actor.org)
    if c.scalar(
        text("""
        SELECT id FROM p032_v1.case_decision WHERE case_id=:case AND kind=:kind
    """),
        args,
    ):
        raise InvalidRecord("requires separate review")
    works = set(sources)
    channel = work = None
    outcome = "confirmed"
    if kind == "attribution":
        for candidate in works:
            label = c.scalar(
                text("""
                SELECT w.channel FROM p032_v1.work w JOIN p032_v1.version_ref r ON r.id=w.brief_ref
                WHERE w.id=:work AND r.org_id=:org
            """),
                dict(args, work=candidate),
            )
            if not label:
                raise InvalidRecord("unknown work")
            if len(works) == 1:
                channel, work = label, candidate
        if not work:
            outcome = "pending" if works else "unknown"
    args.update(channel=channel, work=work, outcome=outcome, proof=actor.proof(c, kind, case, proof_digest))
    return c.scalar(
        text("""
        INSERT INTO p032_v1.case_decision VALUES
            (gen_random_uuid(),:case,:kind,1,:outcome,:channel,:work,:person,NULL,:proof,now())
        RETURNING id
    """),
        args,
    )


def _lock_issuer(c, actor, args):
    if not c.scalar(
        text("""
        SELECT id FROM p032_v1.scope_object WHERE id=:ns AND org_id=:org
        AND kind='issuer' FOR UPDATE
    """),
        args,
    ):
        raise InvalidRecord("unknown issuer")
    _case(c, actor, args["case"], "cashier")


def _require_original(c, args):
    if not c.scalar(
        text("""
        SELECT v.id FROM p032_v1.voucher v JOIN p032_v1.ledger_entry l
          ON l.voucher_id=v.id AND l.action='accept'
        WHERE v.id=:original AND v.case_id=:case AND v.org_id=:org
          AND v.direction='in' AND l.occurred_at<=:occurred
          AND (SELECT action FROM p032_v1.voucher_decision
               WHERE voucher_id=v.id ORDER BY revision DESC LIMIT 1)='accept'
        FOR UPDATE OF v
    """),
        args,
    ):
        raise InvalidRecord("unverified original")


def _fingerprint(namespace, number, case, cents, original, occurred):
    payload = repr((namespace, number, case, cents, original, occurred.isoformat()))
    return sha256(payload.encode()).hexdigest()


def _decision(c, actor, args, revision, action, fingerprint):
    c.execute(
        text("""
        INSERT INTO p032_v1.voucher_decision
        VALUES(:decision,:voucher,:revision,:action,:person,:raw,now())
    """),
        dict(args, revision=revision, action=action),
    )
    if action == "accept":
        receipt = actor.proof(c, "ledger_receipt", args["voucher"], fingerprint)
        c.execute(
            text("""
            INSERT INTO p032_v1.ledger_entry
                (id,voucher_id,decision_id,action,receipt_ref,occurred_at,recorded_at)
            VALUES(gen_random_uuid(),:voucher,:decision,'accept',:receipt,:occurred,now())
        """),
            dict(args, receipt=receipt),
        )
    return action


def resolve_refund(c, actor, case, hold, *, accept, occurred):
    """Settle an existing reservation under the same issuer, case and payment locks."""
    actor.check(c, "cashier", case)
    if type(accept) is not bool or not isinstance(occurred, datetime) or occurred.utcoffset() is None:
        raise ValueError("unverified refund")
    args = dict(org=actor.org, case=case, voucher=hold, person=actor.person, occurred=occurred, decision=uuid4())
    args["ns"] = c.scalar(
        text("""SELECT namespace_id FROM p032_v1.voucher
                WHERE org_id=:org AND case_id=:case AND id=:voucher AND direction='refund'"""), args
    )
    if not args["ns"]:
        raise InvalidRecord("unknown refund")
    _lock_issuer(c, actor, args)
    row = c.execute(
        text("""
        SELECT v.original_id, v.original_no, v.cents, e.digest, d.revision, d.action
        FROM p032_v1.voucher v JOIN p032_v1.voucher_report r ON r.id=v.report_id
        JOIN p032_v1.evidence e ON e.id=r.evidence_ref AND e.org_id=v.org_id
           AND e.kind='voucher_report' AND e.object_ref=r.id
        JOIN p032_v1.voucher_decision d ON d.voucher_id=v.id
        WHERE v.id=:voucher AND v.namespace_id=:ns AND v.case_id=:case AND v.org_id=:org
          AND v.direction='refund' AND EXISTS (
            SELECT 1 FROM p032_v1.voucher_decision
            WHERE voucher_id=v.id AND revision=1 AND action='reserve' AND evidence_ref=r.evidence_ref)
        ORDER BY d.revision DESC LIMIT 1
    """), args
    ).one_or_none()
    if not row or row.digest != _fingerprint(args["ns"], row.original_no, case, row.cents, row.original_id, occurred):
        raise InvalidRecord("unverified refund")
    args["original"] = row.original_id
    _require_original(c, args)
    action = "accept" if accept else "release"
    if row.revision == 2 and row.action == action:
        return "reuse"
    if row.revision != 1 or row.action != "reserve":
        raise InvalidRecord("already settled")
    args["raw"] = actor.proof(c, "refund_" + action, hold, row.digest)
    return _decision(c, actor, args, 2, action, row.digest)


def post(c, actor, case, namespace, number, cents, occurred, *, original=None, report_id=None, reserve=False):
    """Immutable raw number, per-issuer serialization. Amounts in integer cents only."""
    actor.check(c, "cashier", case)
    if (
        type(cents) is not int
        or not 0 < cents < 2**63
        or not isinstance(occurred, datetime)
        or occurred.utcoffset() is None
        or type(reserve) is not bool
        or (reserve and original is None)
        or not isinstance(number, str)
        or not re.fullmatch(r"[A-Z0-9-]{1,64}", number)
    ):
        raise ValueError("unverified receipt")
    args = dict(
        org=actor.org,
        person=actor.person,
        ns=namespace,
        number=number,
        case=case,
        cents=cents,
        original=original,
        direction="in" if original is None else "refund",
        occurred=occurred,
        report=report_id or uuid4(),
        voucher=uuid4(),
        decision=uuid4(),
    )
    _lock_issuer(c, actor, args)
    # The lab issuer permits only an uppercase prefix and a decimal serial.
    match = re.fullmatch(r"([A-Z]*)([0-9]+)", number)
    if not match:
        raise ValueError("unverified serial")
    prefix, digits = match.groups()
    args["pattern"] = "^" + prefix + "0*" + (digits.lstrip("0") or "0") + "$"
    existing = c.execute(
        text("""
        SELECT v.id,v.case_id,v.cents,v.original_id,v.original_no,d.actor_id,d.action,l.occurred_at,e.digest
        FROM p032_v1.voucher v JOIN p032_v1.voucher_report r ON r.id=v.report_id
        JOIN p032_v1.evidence e ON e.id=r.evidence_ref
        JOIN LATERAL (
            SELECT actor_id,action FROM p032_v1.voucher_decision WHERE voucher_id=v.id
            ORDER BY revision DESC LIMIT 1
        ) d ON true LEFT JOIN p032_v1.ledger_entry l ON l.voucher_id=v.id AND l.action='accept'
        WHERE v.org_id=:org AND v.namespace_id=:ns AND v.original_no ~ :pattern
        ORDER BY (v.original_no=:number) DESC LIMIT 1
    """),
        args,
    ).one_or_none()
    if not existing and original is not None:
        _require_original(c, args)
        available = c.scalar(
            text("""
            SELECT base.cents-coalesce(sum(r.cents) FILTER (WHERE
                (SELECT action FROM p032_v1.voucher_decision WHERE voucher_id=r.id
                 ORDER BY revision DESC LIMIT 1) IN ('reserve','accept')),0)
            FROM p032_v1.voucher base LEFT JOIN p032_v1.voucher r ON r.original_id=base.id
            WHERE base.id=:original GROUP BY base.id
        """),
            args,
        )
        if cents > available:
            raise InvalidRecord("refund limit")
    fingerprint = _fingerprint(namespace, number, case, cents, original, occurred)
    args["raw"] = actor.proof(c, "voucher_report", args["report"], fingerprint)
    c.execute(
        text("""
        INSERT INTO p032_v1.voucher_report VALUES(:report,:raw,now(),:person)
    """),
        args,
    )
    if existing:
        same = (existing.case_id, existing.original_no, existing.cents, existing.original_id) == (
            case, number, cents, original
        )
        if same and (
            (existing.action == "accept" and existing.occurred_at == occurred)
            or (reserve and existing.action == "reserve" and existing.digest == fingerprint)
        ):
            return "reuse", existing.id
        c.execute(
            text("""
            INSERT INTO p032_v1.voucher_conflict
            VALUES(gen_random_uuid(),:report,:prior,:actor,NULL,NULL)
        """),
            dict(args, prior=existing.id, actor=existing.actor_id),
        )
        return "conflict", None
    c.execute(
        text("""
        INSERT INTO p032_v1.voucher
            (id,org_id,namespace_id,original_no,case_id,direction,cents,original_id,report_id)
        VALUES(:voucher,:org,:ns,:number,:case,:direction,:cents,:original,:report)
    """),
        args,
    )
    action = "reserve" if reserve else "accept"
    return _decision(c, actor, args, 1, action, fingerprint), args["voucher"]


def totals(c, actor, term, course):
    actor.check(c, "analyst", term)
    if course not in actor.assigned:
        raise InvalidRecord("unassigned course")
    return c.execute(
        text("""
        WITH cash AS (
            SELECT e.id,coalesce(sum(v.cents) FILTER (WHERE v.direction='in'),0) paid,
                   coalesce(sum(v.cents) FILTER (WHERE v.direction='refund'),0) refunded
            FROM p032_v1.enrollment_case e LEFT JOIN (
                SELECT v.* FROM p032_v1.voucher v
                JOIN p032_v1.ledger_entry l ON l.voucher_id=v.id AND l.action='accept'
                WHERE NOT EXISTS(SELECT 1 FROM p032_v1.ledger_entry r WHERE r.reverses=l.id)
            ) v ON v.case_id=e.id
            WHERE e.org_id=:org AND e.term_id=:term AND e.course_id=:course GROUP BY e.id
        ), last AS (
            SELECT DISTINCT ON(case_id,kind) case_id,kind,outcome,work_id
            FROM p032_v1.case_decision ORDER BY case_id,kind,revision DESC
        )
        SELECT coalesce(a.outcome,'unknown') attribution,a.work_id,
               sum(paid) paid,sum(refunded) refunded,sum(paid-refunded) net,
               count(*) FILTER (WHERE paid>refunded AND e.outcome='confirmed') people
        FROM cash LEFT JOIN last a ON a.case_id=cash.id AND a.kind='attribution'
                  LEFT JOIN last e ON e.case_id=cash.id AND e.kind='enrollment'
        GROUP BY coalesce(a.outcome,'unknown'),a.work_id
    """),
        dict(org=actor.org, term=term, course=course),
    ).all()


def transfer(c, sender, receiver, consultation, expected, receipt):
    """One confirmed handover. Both assignments must still be current at acceptance."""
    for actor in (sender, receiver):
        actor.check(c, "admissions", consultation)
    if sender.org != receiver.org or sender.person == receiver.person or not receipt.strip():
        raise InvalidRecord("invalid transfer")
    args = dict(id=consultation, org=sender.org, old=sender.person, new=receiver.person, rev=expected)
    revision = c.scalar(
        text("""
        UPDATE p032_v1.consultation s SET handler_id=:new,revision=revision+1
        FROM p032_v1.prospect p WHERE s.id=:id AND s.handler_id=:old AND s.revision=:rev
          AND p.id=s.prospect_id AND p.org_id=:org RETURNING s.revision
    """),
        args,
    )
    if not revision:
        raise InvalidRecord("stale transfer")
    c.execute(
        text("""
        INSERT INTO p032_v1.handler_change VALUES (:id,:next,:old,:new,:proof)
    """),
        dict(args, next=revision, proof=receiver.proof(c, "handover", consultation, receipt)),
    )
    return revision


def reattribute(c, actor, case, expected, work, proof_digest, *, reviewer=None):
    """A verified unique source can resolve ambiguity. Replacing a known source needs review."""
    _case(c, actor, case, "admissions")
    args = dict(case=case, org=actor.org, person=actor.person, work=work)
    prior = c.execute(
        text("""
        SELECT revision,work_id FROM p032_v1.case_decision
        WHERE case_id=:case AND kind='attribution' ORDER BY revision DESC LIMIT 1
    """),
        args,
    ).one_or_none()
    if not prior or prior.revision != expected or prior.work_id == work:
        raise InvalidRecord("stale attribution")
    if prior.work_id:
        if not reviewer or reviewer.org != actor.org or reviewer.person == actor.person:
            raise InvalidRecord("independent review required")
        reviewer.check(c, "admissions", case)
    args.update(
        reviewer=reviewer.person if prior.work_id else None,
        rev=expected + 1,
        proof=actor.proof(c, "attribution", case, proof_digest),
    )
    result = c.scalar(
        text("""
        INSERT INTO p032_v1.case_decision
        SELECT gen_random_uuid(),:case,'attribution',:rev,'confirmed',w.channel,w.id,
               :person,:reviewer,:proof,now()
        FROM p032_v1.work w JOIN p032_v1.version_ref v ON v.id=w.brief_ref
        WHERE w.id=:work AND v.org_id=:org RETURNING id
    """),
        args,
    )
    if not result:
        raise InvalidRecord("unknown work")
    return result
