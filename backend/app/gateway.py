"""In-process synthetic gateway. No external inference, HTTP retries or implicit releases."""
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
import json
from uuid import UUID, uuid4

from sqlalchemy import text

from .admissions import Job, _store, _validated, digest, prepare_sources
from .call_ledger import Conflict, balance, events, lock_call
from .metering import Cost, fits
from .claims import lock_authorized
from .materials import current
from .retrieval import Draft, Document, Insufficient, assemble, check_draft


@dataclass(frozen=True)
class Prepared:
    job: Job
    docs: tuple[Document, ...]
    draft: Draft
    slot: str
    mode: str
    limit: int

    @property
    def items(self):
        by_id = {doc.chunk: doc for doc in self.docs}
        return tuple((key, by_id[key].body) for key in self.draft.basis)

    @property
    def payload(self):
        q = self.job.brief.query
        data = ["fixture.v1", self.slot, q.channel, q.terms, self.items, self.mode, self.limit]
        return json.dumps(data, default=str, ensure_ascii=False, separators=(",", ":")).encode()

    @property
    def fingerprint(self):
        return sha256(self.payload).hexdigest()


@dataclass(frozen=True)
class Ticket:
    call: UUID
    retrieval: UUID


def prepare(engine, job: Job, read, *, slot="draft", mode="cumulative", limit=400):
    if not job.brief.gateway or not job.brief.index:
        raise Insufficient
    _, _, docs, draft = prepare_sources(engine, job, read)
    return Prepared(job, docs, draft, slot, mode, limit)


def _authorized(c, request, *, recovering=False):
    job = request.job
    if (not job.brief.gateway or not job.brief.index or request.slot not in {"draft", "review"}
            or request.mode not in {"cumulative", "delta", "final"}
            or type(request.limit) is not int or not 0 < request.limit < 2**31):
        raise Insufficient
    states = ("running", "unknown", "handoff") if recovering else ("running",)
    if recovering:
        # Recover by the same task, step, action, attempt and recovery batch. Never claim here.
        revision = c.scalar(text("SELECT revision FROM p032_v1.task WHERE id=:id"),
                            dict(id=job.task.task))
        job = replace(job, revision=revision)
    ceiling, members = _validated(c, job, states=states)
    allowed = {m[0]: m[4] for m in members}
    if (len(request.docs) != len(request.draft.basis)
            or {d.chunk for d in request.docs} != set(request.draft.basis)
            or any(digest(asdict(doc)) != allowed.get(doc.chunk) for doc in request.docs)
            or assemble(request.docs, job.brief.query, request.draft.ranks) != request.draft):
        raise Insufficient
    return ceiling, members


def _find(c, request):
    task = request.job.task
    row = c.execute(text("""
        SELECT a.input_digest,m.id,m.retrieval_id,m.attempt_id,m.item_count,m.input_bytes,
               m.output_limit,m.mode,r.copy_digest,r.task_id,r.step_id,r.attempt_id AS writer
        FROM p032_v1.logical_action a JOIN p032_v1.model_call m ON m.action_id=a.id
        JOIN p032_v1.retrieval r ON r.id=m.retrieval_id
        WHERE a.step_id=:step AND a.slot_key=:slot AND NOT m.released
    """), dict(step=task.step, slot=request.slot)).one_or_none()
    if not row:
        return None
    if ((row.input_digest, row.mode, row.output_limit, row.input_bytes, row.item_count)
            != (request.fingerprint, request.mode, request.limit, len(request.payload), len(request.items))
            or (row.task_id, row.step_id, row.writer, row.attempt_id)
            != (task.task, task.step, request.job.attempt, request.job.attempt)
            or row.copy_digest != digest((request.draft.copy, request.draft.basis))):
        raise Conflict
    stored = c.execute(text("""
        SELECT i.pos,b.chunk_id,i.item_digest FROM p032_v1.call_input i
        JOIN p032_v1.retrieval_item b USING(retrieval_id,lane,pos)
        WHERE call_id=:id ORDER BY i.pos
    """), dict(id=row.id)).all()
    if stored != [(n, item[0], digest(item)) for n, item in enumerate(request.items, 1)]:
        raise Conflict
    return Ticket(row.id, row.retrieval_id)


def reserve(engine, request: Prepared, call: UUID):
    """Commit an immutable intent before any handoff. A denial is audited, not an execution."""
    job = request.job
    task = job.task
    with engine.begin() as c:
        ceiling, members = _authorized(c, request)
        prior = _find(c, request)
        if prior:
            return prior
        book = balance(c, task.task, task.step)
        cost = Cost(1, len(request.payload), request.limit)
        outcome = "reserved" if fits(book.limits, book.used, cost) else "denied"
        if book.blocked:
            outcome = "blocked"
        args = dict(step=task.step, slot=request.slot, limit=request.limit, outcome=outcome,
                    action=uuid4(), call=call, attempt=job.attempt, mode=request.mode,
                    hash=request.fingerprint, size=cost.input_bytes, count=len(request.items))
        c.execute(text("""
            INSERT INTO p032_v1.budget_check(id,step_id,slot_key,requested,outcome)
            VALUES (gen_random_uuid(),:step,:slot,:limit,:outcome)
        """), args)
        if outcome != "reserved":
            return None
        rid = c.scalar(text("SELECT id FROM p032_v1.retrieval WHERE attempt_id=:attempt"), args)
        if rid is None:
            rid = _store(c, job, ceiling, members, request.draft)
        args["rid"] = rid
        existing = c.execute(text("""
            SELECT a.id,a.input_digest,d.new_attempt FROM p032_v1.logical_action a
            JOIN p032_v1.model_call m ON m.action_id=a.id
            JOIN p032_v1.retry_decision d ON d.original_id=m.id
            WHERE a.step_id=:step AND a.slot_key=:slot AND d.new_attempt=:attempt
        """), args).one_or_none()
        if existing:
            if existing.input_digest != request.fingerprint:
                raise Conflict
            args["action"] = existing.id
        else:
            c.execute(text("""
                INSERT INTO p032_v1.logical_action VALUES (:action,:step,:slot,:hash)
            """), args)
        c.execute(text("""
            INSERT INTO p032_v1.model_call
                (id,step_id,attempt_id,action_id,retrieval_id,mode,input_bytes,output_limit,item_count)
            VALUES (:call,:step,:attempt,:action,:rid,:mode,:size,:limit,:count)
        """), args)
        c.execute(text("""
            INSERT INTO p032_v1.call_input VALUES (:call,:rid,'basis',:pos,:item)
        """), [dict(call=call, rid=rid, pos=n, item=digest(item))
               for n, item in enumerate(request.items, 1)])
        c.execute(text("INSERT INTO p032_v1.budget_hold VALUES (:call,:limit)"), args)
        return _find(c, request)


def _event(c, call, kind, proof):
    c.execute(text("""
        INSERT INTO p032_v1.call_event(call_id,kind,proof) VALUES (:id,:kind,:proof)
    """), dict(id=call, kind=kind, proof=proof))


def _transition(c, task, state):
    c.execute(text("""
        UPDATE p032_v1.task SET status=:status,revision=revision+1 WHERE id=:id
    """), dict(id=task, status=state))


def advance(engine, request, ticket, kind):
    """Each committed phase is a separate evidence boundary. A duplicate grants no execution."""
    required = {"sent": set(), "accepted": {"sent"}, "started": {"sent", "accepted"}}
    if kind not in required:
        raise Conflict
    task = request.job.task
    with engine.begin() as c:
        _authorized(c, request)
        if _find(c, request) != ticket:
            raise Conflict
        seen = events(c, ticket.call)
        if kind in seen:
            return False
        book = balance(c, task.task, task.step)
        if (set(seen) != required[kind] or any(proof != request.fingerprint for proof in seen.values())
                or book.blocked or ticket.call not in book.streams):
            raise Conflict
        _event(c, ticket.call, kind, request.fingerprint)
        return True


def timeout(engine, call):
    """A missing response is never proof of non-execution."""
    with engine.begin() as c:
        task, step = lock_call(c, call)
        seen = events(c, call)
        if {"completed", "failed", "timeout"} & seen.keys():
            return False
        if "sent" not in seen or c.scalar(text(
                "SELECT status FROM p032_v1.task WHERE id=:id"), dict(id=task)) != "running":
            raise Conflict
        _event(c, call, "timeout", digest((call, "check-original")))
        _transition(c, task, "unknown")
        return True


def receipt(engine, call, output: str | None):
    """Trusted entry receipt. Recording evidence cannot itself release a candidate."""
    kind = "failed" if output is None else "completed"
    proof = digest((call, kind, output))
    with engine.begin() as c:
        task, step = lock_call(c, call)
        seen = events(c, call)
        if "started" not in seen:
            raise Conflict
        if {"completed", "failed"} & seen.keys():
            if seen.get(kind) != proof:
                raise Conflict
            return False
        _event(c, call, kind, proof)
        if kind == "failed":
            closed = c.scalar(text("""
                UPDATE p032_v1.attempt a SET can_write=false
                FROM p032_v1.model_call m,p032_v1.task t
                WHERE m.id=:call AND a.id=m.attempt_id AND a.can_write
                  AND t.id=:task AND t.status IN ('running','unknown')
                RETURNING a.id
            """), dict(task=task, call=call))
            if closed:
                _transition(c, task, "failed")
        return True


def inspect_call(engine, call):
    """Restricted reconciliation view, never includes the submitted or generated text."""
    with engine.begin() as c:
        task, step = lock_call(c, call)
        seen = events(c, call)
        state = c.scalar(text("SELECT status FROM p032_v1.task WHERE id=:id"), dict(id=task))
        result = c.execute(text("""
            SELECT id,result_id,accepted_ref FROM p032_v1.candidate_handoff WHERE call_id=:id
        """), dict(id=call)).one_or_none()
        book = balance(c, task, step)
        return dict(state=state, events=frozenset(seen), usage=book.streams[call],
                    blocked=book.blocked, handoff=result.id if result else None,
                    acknowledged=bool(result and result.accepted_ref))


def _ready(c, request, ticket, output):
    _authorized(c, request, recovering=True)
    task = request.job.task
    if _find(c, request) != ticket or request.slot != "draft":
        raise Conflict
    book = balance(c, task.task, task.step)
    if book.blocked:
        raise Conflict
    seen = events(c, ticket.call)
    if (any(seen.get(phase) != request.fingerprint for phase in ("sent", "accepted", "started"))
            or seen.get("completed") != digest((ticket.call, "completed", output))):
        raise Conflict
    if not check_draft(request.draft, output, request.draft.basis):
        raise Insufficient
    # A separately requested check cannot be silently skipped on recovery.
    others = c.scalars(text("""
        SELECT id FROM p032_v1.model_call WHERE step_id=:step AND id<>:call AND NOT released
    """), dict(step=task.step, call=ticket.call)).all()
    for key in others:
        if events(c, key).get("completed") != digest((key, "completed", "verified")):
            raise Conflict


def stage(engine, request, ticket, output):
    """Record R7 and J7 together. On a lost response recover the original IDs."""
    with engine.begin() as c:
        _ready(c, request, ticket, output)
        params = dict(call=ticket.call, rid=ticket.retrieval, proof=digest((output, request.draft.basis)))
        previous = c.scalar(text("""
            SELECT id FROM p032_v1.candidate_handoff WHERE call_id=:call AND result_digest=:proof
        """), params)
        if previous:
            return previous
        handoff = c.scalar(text("""
            INSERT INTO p032_v1.candidate_handoff(id,result_id,call_id,retrieval_id,result_digest)
            VALUES (gen_random_uuid(),gen_random_uuid(),:call,:rid,:proof) RETURNING id
        """), params)
        _transition(c, request.job.task.task, "handoff")
        return handoff


def acknowledge(engine, request, ticket, output, handoff, receiver_receipt):
    """Internal receiver confirmation. Replays never create a second result."""
    if not isinstance(receiver_receipt, UUID):
        raise Conflict
    with engine.begin() as c:
        task = request.job.task.task
        if not lock_authorized(c, request.job.task, request.job.recovery, admissions=True):
            raise Insufficient
        params = dict(call=ticket.call, id=handoff, task=task, receipt=receiver_receipt,
                      attempt=request.job.attempt, proof=digest((output, request.draft.basis)))
        prior = c.scalar(text("""
            SELECT h.accepted_ref FROM p032_v1.candidate_handoff h
            JOIN p032_v1.retrieval r ON r.id=h.retrieval_id
            WHERE h.id=:id AND h.call_id=:call AND h.result_digest=:proof
              AND r.task_id=:task AND r.attempt_id=:attempt
        """), params)
        if prior:
            if prior != receiver_receipt:
                raise Conflict
            return False
        _ready(c, request, ticket, output)
        if not c.scalar(text("""
            UPDATE p032_v1.candidate_handoff SET accepted_ref=:receipt
            WHERE id=:id AND call_id=:call AND accepted_ref IS NULL AND result_digest=:proof
              AND EXISTS (SELECT 1 FROM p032_v1.task WHERE id=:task AND status='handoff')
            RETURNING id
        """), params):
            raise Conflict
        c.execute(text("UPDATE p032_v1.attempt SET can_write=false WHERE id=:attempt"), params)
        _transition(c, task, "succeeded")
        return True


def execute_fixture(engine, request, ticket):
    """In-process deterministic adapter. A committed start is required even for a fixture."""
    if type(request) is not Prepared:
        raise Conflict
    if not advance(engine, request, ticket, "started"):
        raise Conflict
    output = request.draft.copy if request.slot == "draft" else "verified"
    if len(output.encode("utf-8")) > request.limit:
        receipt(engine, ticket.call, None)
        return None
    receipt(engine, ticket.call, output)
    return output


def approve_retry(engine, request, ticket, actor):
    """Authenticated fixture editor only. Return the same attempt on concurrent approvals."""
    job = request.job
    if actor != job.task.person or request.slot != "draft":
        raise Insufficient
    with engine.begin() as c:
        # Lock identity, grant, task and step before re-reading the failed writer and revision.
        if not lock_authorized(c, job.task, job.recovery, admissions=True):
            raise Insufficient
        args = dict(task=job.task.task, step=job.task.step, old=job.attempt, call=ticket.call,
                    rid=ticket.retrieval, actor=actor, recovery=job.recovery, payload=request.fingerprint)
        record = c.execute(text("""
            SELECT t.revision,t.status,d.new_attempt,d.revision AS issued
            FROM p032_v1.task t JOIN p032_v1.task_step s ON s.task_id=t.id
            JOIN p032_v1.model_call m ON m.step_id=s.id
            JOIN p032_v1.logical_action a ON a.id=m.action_id
            LEFT JOIN p032_v1.retry_decision d ON d.original_id=m.id
            WHERE t.id=:task AND s.id=:step AND m.id=:call AND m.attempt_id=:old
              AND m.retrieval_id=:rid AND a.input_digest=:payload AND a.slot_key='draft'
        """), args).one_or_none()
        if not record:
            raise Conflict
        if record.new_attempt:
            issued = replace(job, attempt=record.new_attempt, revision=record.issued)
            _authorized(c, replace(request, job=issued))
            return issued
        if record.status != "failed" or "failed" not in events(c, ticket.call):
            raise Conflict
        _validated(c, replace(job, revision=record.revision), states=("failed",), writer=False)
        if _find(c, request) != ticket or c.scalar(text("""
            SELECT count(*) FROM p032_v1.model_call WHERE step_id=:step AND NOT released
        """), args) != 1:
            raise Conflict
        book = balance(c, job.task.task, job.task.step)
        if book.blocked or not fits(book.limits, book.used, Cost(1,len(request.payload),request.limit)):
            raise Conflict
        args.update(new=uuid4(), revision=record.revision+1)
        c.execute(text("""
            INSERT INTO p032_v1.attempt(id,step_id,recovery_id,try_no,can_write)
            SELECT :new,:step,:recovery,max(try_no)+1,true FROM p032_v1.attempt WHERE step_id=:step
        """), args)
        c.execute(text("""
            INSERT INTO p032_v1.retry_decision(original_id,failure,actor_id,step_id,new_attempt,revision)
            VALUES (:call,'failed',:actor,:step,:new,:revision)
        """), args)
        c.execute(text("UPDATE p032_v1.model_call SET released=true WHERE id=:call"), args)
        _transition(c, job.task.task, "running")
        return replace(job, attempt=args["new"], revision=args["revision"])

def close_revoked(engine, job):
    """Invalidate a live writer when its original source decision is no longer current.

    The ledger is untouched. Late receipts still belong to the original call.
    """
    with engine.begin() as c:
        if not job.brief.gateway or not lock_authorized(c, job.task, job.recovery, admissions=True):
            raise Insufficient
        params = dict(task=job.task.task, attempt=job.attempt, step=job.task.step,
                      recovery=job.recovery, pin=job.brief.ceiling)
        if not c.scalar(text("""
            SELECT t.id FROM p032_v1.task t
            JOIN p032_v1.task_grant g ON g.id=t.grant_id
            JOIN p032_v1.version_ref v ON v.id=g.ceiling_ref
            WHERE t.id=:task AND t.status IN ('running','unknown','handoff') AND v.digest=:pin
        """), params):
            return False
        if all(current(c, s.scope) == s.permit
               for s in sorted(job.brief.sources, key=lambda s: s.permit.scope)):
            return False
        if not c.scalar(text("""
            UPDATE p032_v1.attempt SET can_write=false
            WHERE id=:attempt AND step_id=:step AND recovery_id=:recovery AND can_write
            RETURNING id
        """), params):
            return False
        _transition(c, job.task.task, "invalid")
        return True


def recovery_plan(engine, call):
    """Read-only operator guidance. No branch is authorization to issue another model request."""
    snapshot = inspect_call(engine, call)
    seen = snapshot["events"]
    if snapshot["blocked"]:
        action = "audit_meter"
    elif snapshot["state"] == "invalid":
        action = "isolate"
    elif snapshot["acknowledged"]:
        action = "done"
    elif snapshot["handoff"]:
        action = "check_receiver"
    elif "failed" in seen:
        action = "check_retry_decision"
    elif "completed" in seen:
        action = "check_candidate"
    else:
        action = "check_original"
    return dict(call=call, action=action, handoff=snapshot["handoff"],
                meter=snapshot["usage"].state, charged=snapshot["usage"].charged)
