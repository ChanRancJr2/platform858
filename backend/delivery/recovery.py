"""Recovery from a separately captured, trusted synthetic control list. Never recover live traffic."""

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from hashlib import sha256
import re
from uuid import UUID, uuid4

from sqlalchemy import text

from app import bundle, gateway
from app.retrieval import Insufficient
from . import reconcile as rec, seed
from .stack import ensure


@dataclass(frozen=True)
class Control:
    base: str
    gap: str
    end: str
    at: datetime
    calls: frozenset[UUID]
    operations: frozenset[UUID]

    def __post_init__(self):
        values = {self.base, self.gap, self.end}
        ensure(len(values) == 3 and all(re.fullmatch("[a-f0-9]{64}", s) for s in values),
               "unverified recovery references")
        ensure(self.at.tzinfo and self.at <= datetime.now(timezone.utc) and self.calls and self.operations
               and all(isinstance(i, UUID) for i in self.calls | self.operations), "missing current controls")


def identifiers(state, name):
    return frozenset(UUID(row["id"]) for row in state[name].values())


def authorize(stack, scene, pair, control):
    ensure(stack.purpose == "restore" and stack.clearance is None and isinstance(control, Control)
           and control.base == pair.digest and datetime.fromisoformat(pair.contents["point"]) <= control.at,
           "missing current evidence")
    pair.verify()
    room = scene.desk
    batch = uuid4()
    tracks = {k: replace(s, recovery=batch) for k, s in room.studio.tracks.items()}
    notices = tuple(replace(n, recovery=batch) for n in room.notices)
    updated = replace(room, notices=notices, studio=replace(room.studio, tracks=tracks))
    raw = bundle.encode(updated, media=set())
    ensure(bundle.decode(raw, scene.blobs, engine=stack.engine) == updated, "invalid re-bound media")
    digest = sha256(raw).hexdigest()
    with stack.engine.begin() as c:
        stack.verify_owner(c)
        gate = c.execute(text("SELECT * FROM rehearsal.gate FOR UPDATE")).one()
        ensure(gate.phase == "locked" and gate.generation == stack.generation and gate.release == stack.release
               and gate.descriptor == stack.descriptor, "wrong recovery binding")
        current = rec.capture(c)
        ensure(rec.fingerprint(current) == control.end and identifiers(current, "model_call") == control.calls
               and identifiers(current, "operation") == control.operations, "unreconciled facts")
        # Old attempts are evidence, not live writers. Quarantine all old unfinished delegations.
        removed = c.execute(text("UPDATE p032_v1.attempt SET can_write=false WHERE can_write")).rowcount
        params = dict(proof=uuid4(), org=room.org, env=room.environment, batch=batch, digest=control.gap)
        c.execute(text("""INSERT INTO p032_v1.evidence
          (id,org_id,environment_ref,issuer,kind,object_ref,digest,recorded_at)
          VALUES(:proof,:org,:env,'local-recovery','recovery',:batch,:digest,now())"""), params)
        c.execute(text("INSERT INTO p032_v1.recovery_batch VALUES(:batch,:env,:proof,now())"), params)
        held = c.execute(text("""INSERT INTO p032_v1.grant_revocation
          SELECT t.grant_id,:proof,clock_timestamp() FROM p032_v1.task t
          WHERE t.status NOT IN ('succeeded','failed','invalid','superseded')
          ON CONFLICT DO NOTHING"""), params).rowcount
        ensure(held >= len(control.calls) and not c.scalar(text("""
          SELECT count(*) FROM rehearsal.probe p JOIN p032_v1.task t ON p.task_id=t.id
          WHERE t.status<>'succeeded'""")), "unfinished work must be quarantined")
        c.execute(text("UPDATE rehearsal.gate SET descriptor=:digest"), {"digest": digest})
        c.execute(text("""INSERT INTO rehearsal.clearance(generation,descriptor,gap_digest,batch_id)
          VALUES(:generation,:descriptor,:gap,:batch)"""),
          dict(generation=stack.generation, descriptor=digest, gap=control.gap, batch=batch))
    stack.descriptor = digest
    scene.desk, scene.raw = updated, raw
    scene.tokens = seed.fresh_sessions(stack, scene.accounts)
    stack.clearance = control.gap
    return dict(attempts_frozen=removed, delegations_held=held, accounts_rotated=len(scene.tokens),
                new_batch=batch not in [v.recovery for v in room.studio.tracks.values()])


def verify_holds(stack, jobs):
    plans = []
    for request, ticket, _ in jobs:
        status = gateway.inspect_call(stack.engine, ticket.call)
        plan = gateway.recovery_plan(stack.engine, ticket.call)
        ensure(status["state"] == "unknown" and plan["action"] == "check_original"
               and not status["acknowledged"] and plan["charged"] == request.limit
               and status["usage"].actual is None and plan["meter"] == "pending", "unresolved call changed")
        try:
            gateway.reserve(stack.engine, request, uuid4())
        except Insufficient:
            pass
        else:
            raise ValueError("unsafe repeat of old work")
        ensure(gateway.inspect_call(stack.engine, ticket.call) == status, "changed call during verification")
        plans.append(plan["action"])
    return plans

def core(stack, b, gap, previous, room):
    from . import scenarios as flow, faults
    market = flow.market
    current = market.rows(b)
    first = current["M01"]
    ensure(b.get("editor").status_code == 503 and b.get("alice", "teaching").status_code == 503,
           "non-core service open")
    ensure(flow.Browser(b.client, previous).get("admissions", "reception").status_code in (401, 404),
           "old session remains valid")
    ensure(first["enrolled"] and first["source"] == "XHS-A" and first["net"] == 198000, "lost payment")
    ensure(b.get("reviewer", "operations/current", gap["dispatch"]).status_code in (404, 503),
           "non-core receipt visible")
    result = b.get("cashier", "operations/current", gap["payment_key"])
    ensure(result.status_code == 200 and result.json()["operation_id"] == gap["payment_op"],
           "core cannot verify original payment")
    market.rows(b, "cashier")
    ensure(market.cash(b, first, "P02", 148000)["state"] == "reuse", "repeated payment")
    second = current["M02"]
    market.register(b, second)
    ensure(market.item(b, "M02")["source"] == "XHS-B", "manual work not restored")
    ensure(faults.ticks(stack) == 0, "worker active before clearance")
    with stack.engine.begin() as c:
        stack.verify_owner(c)
        market.local(c)
        m = room.market
        actor = market.Operator(room.org, next(iter(m.staff)), "analyst", frozenset([m.term, m.course]),
                                room.environment)
        records = list(market.enrollment.totals(c, actor, m.term, m.course))
        totals = (sum(r.net for r in records), sum(r.people for r in records))
        ensure(totals == (198000, 1) and c.scalar(text("SELECT count(*) FROM ledger_entry")) == 2,
               "wrong ledger totals")
        result = c.execute(text("""UPDATE rehearsal.clearance a SET core_checked=true
              FROM rehearsal.gate g WHERE g.generation=a.generation AND g.descriptor=a.descriptor
              AND a.generation=:generation AND a.gap_digest=:gap AND g.phase='core' AND NOT a.core_checked"""),
              dict(generation=stack.generation, gap=stack.clearance))
        ensure(result.rowcount == 1, "invalid recovery order")
    return dict(net_cents=int(totals[0]), people=int(totals[1]), entries=2, checkout="reuse", original_key=True,
                new_contact="M02", non_core=503, previous_session_denied=True)


def check_active(stack, b, gap, previous, jobs, room):
    from . import scenarios as flow
    school = flow.school
    ensure(flow.Browser(b.client, previous).get("editor").status_code in (401, 404), "old editor still active")
    ensure(b.read(slot="XHS-A")["state"] == "confirmed" and b.read(slot="DY-B")["state"] == "confirmed"
           and b.read(slot="BL-A")["state"] == "blocked", "stale release")
    ensure(b.get("editor", gap["old"]).status_code == b.get("alice", gap["page"]).status_code == 404,
           "revoked media restored")
    retained = b.get("editor", gap["retained"])
    ensure(retained.status_code == 200 and sha256(retained.content).hexdigest()
           == room.slots["DY-B"].releases["DY-B"].digest, "approved clip differs")
    response = b.get("reviewer", "operations/current", gap["dispatch"])
    ensure(response.status_code == 200 and response.json()["operation_id"] == gap["operation"],
           "dispatch evidence missing")
    ensure(b.get("editor", "operations/current", gap["dispatch"]).status_code == 404, "receipt exposed")
    school.view(b)
    school.send(b, gap["answer"], 1, code=409)
    receipt = b.get("alice", gap["receipt_path"]).json()["receipt"]
    ensure(receipt["id"] == gap["receipt"] and b.get("dan", gap["receipt_path"]).status_code == 404,
           "lost paper or unauthorized receipt")
    teacher = school.view(b, "instructor")
    grade = teacher["learners"][0]["grades"][0]
    ensure(grade["id"] == gap["grade"] and grade["total"] == 5, "signed grade changed")
    with stack.engine.begin() as c:
        stack.verify_owner(c)
        summary = tuple(c.execute(text("""SELECT (SELECT count(*) FROM p032_v1.delivery),
          (SELECT count(*) FROM p032_v1.delivery_confirmation), (SELECT count(*) FROM p032_v1.paper_receipt),
          (SELECT count(*) FROM p032_v1.grade_sign), (SELECT count(*) FROM p032_v1.model_call)""")).one())
        ensure(summary == (10, 9, 1, 1, len(jobs)), "unexpected delivery or exam counts")
    pending = b.read("reviewer", "BL-B")
    ensure(pending["state"] == "unknown", "missing outstanding delivery")
    ensure([flow.rights.check(b, "BL-B") for _ in range(2)] == ["mismatch", "confirmed"],
           "original receipt not reconciled")
    resolved = b.read("reviewer", "BL-B")
    ensure(resolved["delivery"] == pending["delivery"]
           and [r["verdict"] for r in resolved["observations"]] == ["unknown", "mismatch", "matched"],
           "wrong pending delivery or changed observations")
    with stack.engine.begin() as c:
        stack.verify_owner(c)
        counts = c.execute(text("""SELECT (SELECT count(*) FROM p032_v1.delivery),
                                    (SELECT count(*) FROM p032_v1.delivery_confirmation)""")).one()
        ensure(tuple(counts) == (10, 10), "original dispatch duplicated")
    return dict(deliveries=summary[0], before_check=summary[1], confirmed=counts[1],
                observed=["unknown", "mismatch", "matched"], papers=summary[2], grades=summary[3],
                signed=grade["total"], dispatch_original=True, old_access=[404, 404], old_answer=409,
                retained_media=retained.status_code, held=verify_holds(stack, jobs))
