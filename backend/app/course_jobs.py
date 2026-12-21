"""Single-source transcription jobs. Trusted task inputs, separate short transactions."""

from dataclasses import dataclass
from hashlib import sha256
from uuid import UUID, uuid4

from sqlalchemy import text

from .claims import AcceptedTask, lock_authorized
from .materials import Permit, Scope, current
from .retrieval import Insufficient


@dataclass(frozen=True)
class Job:
    task: AcceptedTask
    scope: Scope
    permit: Permit

    @property
    def inventory(self):
        return sha256(
            f"transcribe|{self.scope.version}|{self.permit.scope}|{self.permit.rev}".encode()
        ).hexdigest()


def _lock(c, job, recovery, *, read_only=False):
    t = job.task
    if (
        job.scope.purpose != "processing"
        or job.scope.org != t.org
        or not lock_authorized(c, t, recovery, transcription=True, read_only=read_only)
    ):
        raise Insufficient
    row = c.execute(
        text("""
        SELECT t.status,t.revision,e.environment_ref,v.duration_ms
        FROM p032_v1.task t JOIN p032_v1.task_grant g ON g.id=t.grant_id
        JOIN p032_v1.version_ref r ON r.id=g.ceiling_ref
        JOIN p032_v1.input_version i ON i.id=t.input_id
        JOIN p032_v1.version_ref inventory ON inventory.id=i.inventory_ref AND inventory.org_id=r.org_id
        JOIN p032_v1.evidence e ON e.id=g.issued_ref AND e.object_ref=g.id
        JOIN p032_v1.asset_version v ON v.id=:version
        WHERE t.id=:task AND r.org_id=:org AND r.digest=:digest AND inventory.digest=:digest
          AND r.kind='ceiling' AND inventory.kind='inventory' AND v.duration_ms>0
    """),
        dict(version=job.scope.version, task=t.task, org=t.org, digest=job.inventory),
    ).one_or_none()
    if not row or current(c, job.scope) != job.permit:
        raise Insufficient
    return row


def status(c, job, recovery):
    """Authorized view of one assigned source without claiming an attempt."""
    return _lock(c, job, recovery, read_only=True)


def start(c, job, recovery, expected, *, manual=False):
    """An idempotent click includes the observed failed revision. Never retry unknown."""
    row = _lock(c, job, recovery)
    if row.revision != expected or row.status != ("failed" if manual else "queued"):
        return None
    key = uuid4()
    params = dict(task=job.task.task, step=job.task.step, attempt=key, recovery=recovery)
    if not c.scalar(
        text("""
        UPDATE p032_v1.task SET status='running',revision=revision+1
        WHERE id=:task AND ready_at<=statement_timestamp()
          AND NOT EXISTS(SELECT 1 FROM p032_v1.attempt WHERE step_id=:step AND can_write)
        RETURNING id
    """),
        params,
    ):
        return None
    c.execute(
        text("""
        INSERT INTO p032_v1.attempt (id,step_id,recovery_id,try_no,can_write)
        SELECT :attempt,:step,:recovery,coalesce(max(try_no),0)+1,true
        FROM p032_v1.attempt WHERE step_id=:step
    """),
        params,
    )
    return key


def record(c, job, recovery, attempt, outcome, digest, *, reconciled=False):
    """Unknown retains the original attempt. Only an explicit lookup can resolve it."""
    if outcome not in ("failed", "unknown", "succeeded") or not digest.strip():
        raise ValueError("outcome")
    row = _lock(c, job, recovery)
    if row.status != ("unknown" if reconciled else "running") or (reconciled and outcome == "unknown"):
        return False
    args = dict(
        attempt=attempt,
        step=job.task.step,
        task=job.task.task,
        recovery=recovery,
        status=outcome,
        active=outcome == "unknown",
        org=job.task.org,
        env=row.environment_ref,
        kind="transcribe_" + outcome,
        digest=digest,
    )
    if not c.scalar(
        text("""
        UPDATE p032_v1.attempt SET can_write=:active WHERE id=:attempt
        AND step_id=:step AND recovery_id=:recovery AND can_write RETURNING id
    """),
        args,
    ):
        return False
    c.execute(
        text("""
        INSERT INTO p032_v1.evidence
          (id,org_id,environment_ref,issuer,kind,object_ref,digest,recorded_at)
        VALUES (gen_random_uuid(),:org,:env,'04',:kind,:attempt,:digest,now())
    """),
        args,
    )
    c.execute(text("UPDATE p032_v1.task SET status=:status,revision=revision+1 WHERE id=:task"), args)
    return True


def ready(c, jobs, recovery):
    if not jobs or len({j.task.org for j in jobs}) != 1 or len({j.scope.audience for j in jobs}) != 1:
        raise Insufficient
    rows = [_lock(c, j, recovery) for j in sorted(jobs, key=lambda j: j.task.task)]
    return all(row.status == "succeeded" for row in rows)
