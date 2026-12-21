"""Internal commands for trusted, scoped operators. No external delivery or money movement."""

from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import text

from .impact import InvalidRecord, submission_gaps
from .materials import Permit, Scope, current


@dataclass(frozen=True)
class Operator:
    """Server-side assignment from the caller, never deserialize from client input."""

    org: UUID
    person: UUID
    role: str
    assigned: frozenset[UUID]
    environment: UUID
    issuer: str = "01"

    def check(self, c, role, subject):
        if (
            not c.in_transaction()
            or c.connection.driver_connection.autocommit
            or c.get_isolation_level() != "READ COMMITTED"
        ):
            raise RuntimeError("requires a READ COMMITTED transaction")
        c.execute(text("SET LOCAL lock_timeout='3s'"))
        if (
            role != self.role
            or subject not in self.assigned
            or not c.scalar(
                text("""
            SELECT 1 FROM p032_v1.person p JOIN p032_v1.version_ref v ON v.org_id=p.org_id
            WHERE p.org_id=:org AND p.id=:person AND v.id=:env AND v.kind='environment'
        """),
                dict(org=self.org, person=self.person, env=self.environment),
            )
        ):
            raise InvalidRecord("unassigned operator")

    def proof(self, c, kind, subject, digest):
        return c.scalar(
            text("""
            INSERT INTO p032_v1.evidence
                (id,org_id,environment_ref,issuer,kind,object_ref,digest,recorded_at)
            VALUES(gen_random_uuid(),:org,:env,:issuer,:kind,:subject,:digest,now()) RETURNING id
        """),
            dict(org=self.org, env=self.environment, issuer=self.issuer, kind=kind, subject=subject, digest=digest),
        )


def _submission(c, actor, sid):
    actor.check(c, "reviewer", sid)
    args = dict(sid=sid, org=actor.org)
    if not c.scalar(
        text("""
        SELECT w.id FROM p032_v1.submission s JOIN p032_v1.edition e ON e.id=s.edition_id
        JOIN p032_v1.work w ON w.id=e.work_id JOIN p032_v1.version_ref b ON b.id=w.brief_ref
        WHERE s.id=:sid AND b.org_id=:org FOR UPDATE OF w
    """),
        args,
    ):
        raise InvalidRecord("unknown work")
    row = c.execute(
        text("""
        SELECT s.channel,s.edition_id,e.final_ref,v.digest,d.maker_id,
               ARRAY(SELECT person_id FROM p032_v1.edition_maker WHERE edition_id=e.id) makers
        FROM p032_v1.submission s JOIN p032_v1.edition e ON e.id=s.edition_id
        JOIN p032_v1.draft_version d ON d.id=e.draft_id
        JOIN p032_v1.work w ON w.id=e.work_id AND w.revision=d.revision
        JOIN p032_v1.version_ref v ON v.id=e.final_ref
        JOIN p032_v1.trial_check t ON t.id=e.trial_id AND t.accepted
        LEFT JOIN p032_v1.media_version m ON m.id=e.media_id
        LEFT JOIN p032_v1.media_product p ON p.id=m.product_id
        LEFT JOIN p032_v1.asset_version f ON f.id=m.output_ref
        WHERE s.id=:sid AND s.expected_count>0 AND v.org_id=:org
          AND ((e.media_id IS NULL AND t.format_key='text') OR
               (p.work_id=w.id AND p.recipe_ref=t.template_ref AND t.aspect=m.aspect
                AND t.format_key='video' AND f.digest=v.digest))
          AND NOT EXISTS (SELECT 1 FROM p032_v1.submission newer
              WHERE newer.edition_id=e.id AND newer.id<>s.id AND newer.submitted_at>=s.submitted_at)
    """),
        args,
    ).one_or_none()
    if (
        not row
        or row.maker_id not in row.makers
        or actor.person in row.makers
        or submission_gaps(c, actor.org, sid)
    ):
        raise InvalidRecord("stale submission, maker or incomplete review")
    for u in c.execute(
        text("""
        SELECT u.asset_version_id,u.scope_id,u.rev,p.applies_to FROM p032_v1.submission_item i
        JOIN p032_v1.actual_use u ON u.id=i.use_id JOIN p032_v1.permit_scope p ON p.id=u.scope_id
        WHERE i.submission_id=:sid ORDER BY u.scope_id
    """),
        args,
    ):
        wanted = Scope(actor.org, u.asset_version_id, "admissions", u.applies_to)
        if current(c, wanted) != Permit(u.scope_id, u.rev):
            raise InvalidRecord("permission changed")
    return row


def review(c, actor, sid, accepted, reason_digest):
    _submission(c, actor, sid)
    if type(accepted) is not bool or not reason_digest.strip():
        raise ValueError("decision")
    if c.scalar(text("SELECT id FROM p032_v1.approval WHERE submission_id=:sid"), dict(sid=sid)):
        raise InvalidRecord("already reviewed")
    proof = actor.proof(c, "review", sid, reason_digest)
    return c.scalar(
        text("""
        INSERT INTO p032_v1.approval VALUES(gen_random_uuid(),:sid,1,:person,:accepted,:proof)
        RETURNING id
    """),
        dict(sid=sid, person=actor.person, accepted=accepted, proof=proof),
    )


def dispatch(c, actor, sid):
    row = _submission(c, actor, sid)
    args = dict(sid=sid, edition=row.edition_id, channel=row.channel, final=row.final_ref)
    existing = c.scalar(
        text("""
        SELECT id FROM p032_v1.delivery WHERE edition_id=:edition AND non_delivery_ref IS NULL
    """),
        args,
    )
    if existing:
        return existing, False
    approval = c.scalar(
        text("""
        SELECT id FROM p032_v1.approval WHERE submission_id=:sid AND accepted
    """),
        args,
    )
    if not approval:
        raise InvalidRecord("unsigned")
    delivery = uuid4()
    args.update(
        approval=approval,
        delivery=delivery,
        duty=uuid4(),
        event=uuid4(),
        actor=actor.proof(c, "dispatch", delivery, str(actor.person)),
        snapshot=actor.proof(c, "delivery_snapshot", delivery, row.digest),
    )
    c.execute(
        text("""
        INSERT INTO p032_v1.domain_event VALUES('01',:event,'DeliveryRequested',1,'delivery',
            :delivery,1,1,now(),now(),now(),:actor,:event,:event,:final)
    """),
        args,
    )
    c.execute(
        text("""
        INSERT INTO p032_v1.duty VALUES(:duty,'01',:event,'01','delivery','simulate',:final)
    """),
        args,
    )
    c.execute(
        text("""
        INSERT INTO p032_v1.delivery
            (id,submission_id,edition_id,channel,approval_id,signed,snapshot_ref,duty_id)
        VALUES(:delivery,:sid,:edition,:channel,:approval,true,:snapshot,:duty)
    """),
        args,
    )
    return delivery, True


def reconcile(c, actor, sid, delivery, message, channel, edition, digest, occurred=None):
    """Only a dated success for the original edition can close the original delivery."""
    actor.check(c, "reviewer", sid)
    args = dict(sid=sid, delivery=delivery, org=actor.org, key=message)
    row = c.execute(
        text("""
        SELECT d.edition_id,d.channel,e.digest FROM p032_v1.delivery d
        JOIN p032_v1.evidence e ON e.id=d.snapshot_ref AND e.object_ref=d.id
        WHERE d.id=:delivery AND d.submission_id=:sid AND e.org_id=:org
            AND e.kind='delivery_snapshot' FOR UPDATE OF d
    """),
        args,
    ).one_or_none()
    if not row or not message.strip() or (occurred is not None and occurred.tzinfo is None):
        raise InvalidRecord("wrong delivery or time")
    fingerprint = f"{channel}|{edition}|{digest}"
    previous = c.execute(
        text("""
        SELECT e.digest,o.occurred_at FROM p032_v1.delivery_observation o
        JOIN p032_v1.evidence e ON e.id=o.proof_ref
        WHERE o.delivery_id=:delivery AND o.source_key='simulation' AND o.message_key=:key
    """),
        args,
    ).one_or_none()
    if previous:
        if tuple(previous) != (fingerprint, occurred):
            raise InvalidRecord("receipt key conflict")
        return "duplicate"
    matched = (row.channel, row.edition_id, row.digest) == (channel, edition, digest)
    verdict = ("unknown" if occurred is None else "matched") if matched else "mismatch"
    args.update(
        obs=uuid4(),
        verdict=verdict,
        occurred=occurred,
        proof=actor.proof(c, "observation", delivery, fingerprint),
    )
    c.execute(
        text("""
        INSERT INTO p032_v1.delivery_observation
        VALUES(:obs,:delivery,'simulation',:key,:verdict,:occurred,now(),:proof)
    """),
        args,
    )
    # Keep late receipts as evidence even when the edition can no longer be used.
    stop = c.execute(
        text("""
        SELECT s.id,d.valid_from FROM p032_v1.submission_item i
        JOIN p032_v1.actual_use u ON u.id=i.use_id
        JOIN p032_v1.suspension s ON s.scope_id=u.scope_id AND s.rev>u.rev
        JOIN p032_v1.permit_decision d ON d.scope_id=s.scope_id AND d.rev=s.rev
        WHERE i.submission_id=:sid AND NOT d.is_allowed ORDER BY d.valid_from LIMIT 1
    """),
        args,
    ).one_or_none()
    if stop and matched:
        if occurred is None:
            return "investigate"
        from .impact import request_withdrawal

        request_withdrawal(
            c, actor.org, stop.id, delivery, actor.proof(c, "withdraw_request", delivery, message)
        )
        if occurred >= stop.valid_from:
            actor.proof(c, "delivery_after_stop", delivery, message)
            return "incident"
        return "withdraw"
    if verdict != "matched":
        return verdict
    added = c.scalar(
        text("""
        INSERT INTO p032_v1.delivery_confirmation VALUES
            (gen_random_uuid(),:delivery,:obs,'matched',:occurred,1,now(),:proof)
        ON CONFLICT (delivery_id,revision) DO NOTHING RETURNING id
    """),
        args,
    )
    return "confirmed" if added else "duplicate"


def trial(c, actor, template, sample, fmt, aspect, *, approved, regions, viewport):
    """Record the editor's decision over measured protected boxes in source coordinates."""
    actor.check(c, "editor", template)
    if (
        fmt not in ("text", "video")
        or not aspect.strip()
        or type(approved) is not bool
        or not regions
        or not _box(viewport)
        or not all(_box(box) for box in regions)
    ):
        raise ValueError("invalid trial")
    left, top, right, bottom = viewport
    accepted = approved and all(
        left <= x and top <= y and x2 <= right and y2 <= bottom for x, y, x2, y2 in regions
    )
    params = dict(template=template, sample=sample, fmt=fmt, aspect=aspect, org=actor.org, accepted=accepted)
    if not c.scalar(
        text("""
        SELECT t.id FROM p032_v1.version_ref t JOIN p032_v1.version_ref s ON s.org_id=t.org_id
        WHERE t.id=:template AND s.id=:sample AND t.kind='template' AND t.org_id=:org
        FOR UPDATE OF t
    """),
        params,
    ):
        raise InvalidRecord("unverified template")
    key = uuid4()
    params.update(
        key=key, proof=actor.proof(c, "trial", key, repr((actor.person, viewport, regions, approved)))
    )
    c.execute(
        text("""
        INSERT INTO p032_v1.trial_check VALUES(:key,:template,:fmt,:aspect,:sample,:accepted,:proof)
    """),
        params,
    )
    return key, accepted


def _box(box):
    return (
        len(box) == 4 and all(type(n) is int and n >= 0 for n in box) and box[0] < box[2] and box[1] < box[3]
    )


def accept_return(c, actor, product, expected, aspect, trial_id, production, output, checksum, permits):
    """Register an already rechecked local edit. No file transfer. Caller supplies frozen permits."""
    actor.check(c, "video_editor", product)
    params = dict(
        product=product,
        org=actor.org,
        aspect=aspect,
        output=output,
        checksum=checksum,
        production=production,
        trial=trial_id,
    )
    if not permits or not c.scalar(
        text("""
        SELECT p.id FROM p032_v1.media_product p
        JOIN p032_v1.trial_check t ON t.template_ref=p.recipe_ref
        JOIN p032_v1.version_ref v ON v.id=p.recipe_ref
        JOIN p032_v1.version_ref r ON r.id=:production AND r.org_id=v.org_id
        JOIN p032_v1.asset_version f ON f.id=:output AND f.digest=:checksum AND f.duration_ms>0
        JOIN p032_v1.asset a ON a.id=f.asset_id AND a.org_id=v.org_id
        WHERE p.id=:product AND t.id=:trial AND t.aspect=:aspect AND t.format_key='video'
          AND t.accepted AND v.org_id=:org FOR UPDATE OF p
    """),
        params,
    ):
        raise InvalidRecord("missing trial or file")
    for scope, permit in sorted(permits, key=lambda pair: pair[1].scope):
        if scope.org != actor.org or scope.purpose != "external_edit" or current(c, scope) != permit:
            raise InvalidRecord("editing permission changed")
    last = c.execute(
        text("""
        SELECT m.id,m.revision,m.production_ref,m.aspect,f.digest
        FROM p032_v1.media_version m JOIN p032_v1.asset_version f ON f.id=m.output_ref
        WHERE m.product_id=:product ORDER BY m.revision DESC LIMIT 1
    """),
        params,
    ).one_or_none()
    if not last or last.aspect != aspect:
        raise InvalidRecord("wrong product")
    if (last.digest, last.production_ref) == (checksum, production) and last.revision == expected + 1:
        return last.id, False
    if last.revision != expected or last.digest == checksum:
        raise InvalidRecord("stale return")
    key = uuid4()
    params.update(
        key=key,
        rev=expected + 1,
        proof=actor.proof(c, "return", key, repr((actor.person, trial_id, checksum, permits))),
    )
    c.execute(
        text("""
        INSERT INTO p032_v1.media_version VALUES(:key,:product,:rev,:aspect,:production,:output,:proof)
    """),
        params,
    )
    return key, True
