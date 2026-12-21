"""Transaction primitives for the single-step rehearsal and admissions preparation."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Connection, text


@dataclass(frozen=True)
class GrantBasis:
    scope_id: UUID
    kind: str
    revision: int


@dataclass(frozen=True)
class AcceptedTask:
    """Trusted acceptance record, never reconstructed from grant_identity rows."""

    task: UUID
    step: UUID
    grant: UUID
    input_id: UUID
    account: UUID
    person: UUID
    org: UUID
    issued_ref: UUID
    basis: frozenset[GrantBasis]


def lock_authorized(conn: Connection, task: AcceptedTask, recovery: UUID, *, read_only=False, admissions=False, transcription=False) -> bool:
    if not conn.in_transaction() or conn.get_isolation_level() != "READ COMMITTED":
        raise RuntimeError("a READ COMMITTED transaction is required")
    if conn.connection.driver_connection.autocommit:
        raise RuntimeError("autocommit is not supported")

    scope_ids = {basis.scope_id for basis in task.basis}
    kinds = {basis.kind for basis in task.basis}
    if len(scope_ids) != len(task.basis) or kinds != {"account", "role", "member"}:
        return False

    action, purpose = ("prepare_draft", "admissions") if admissions else ("verify_input", "rehearsal")
    if transcription:
        if admissions:
            return False
        action, purpose = "transcribe", "processing"
    params = {**vars(task), "action": action, "purpose": purpose, "scopes": list(scope_ids), "recovery": recovery}
    # Revocation must take conflicting locks in the same order, including the
    # parent grant before appending a grant_revocation.
    locked = conn.scalars(text("""
        SELECT id FROM p032_v1.identity_scope
        WHERE id = ANY(:scopes) AND person_id = :person
        ORDER BY id FOR SHARE
    """), params).all()
    if set(locked) != scope_ids:
        return False
    mode = "FOR SHARE" if read_only else "FOR UPDATE"
    for statement in (
        "SELECT id FROM p032_v1.task_grant WHERE id = :grant FOR SHARE",
        "SELECT id FROM p032_v1.task WHERE id = :task AND grant_id = :grant " + mode,
        "SELECT id FROM p032_v1.task_step WHERE id = :step AND task_id = :task " + mode,
    ):
        if conn.scalar(text(statement), params) is None:
            return False

    # A fresh statement sees committed changes made while we waited for locks.
    authorized = conn.scalar(text("""
        SELECT EXISTS (
            SELECT 1 FROM p032_v1.task_grant g
            JOIN p032_v1.account a ON a.id = g.account_id
            JOIN p032_v1.evidence e ON e.id = g.issued_ref
            JOIN p032_v1.recovery_batch b ON b.environment_ref = e.environment_ref
            JOIN p032_v1.task t ON t.grant_id = g.id
            WHERE g.id = :grant AND g.input_id = :input_id AND g.issued_ref = :issued_ref
              AND g.account_id = :account AND g.person_id = :person
              AND a.org_id = :org AND e.org_id = :org AND b.id = :recovery
              AND g.action_key = :action AND g.purpose = :purpose
              AND t.id = :task AND t.owner_module = '04'
              AND NOT EXISTS (SELECT 1 FROM p032_v1.grant_revocation WHERE grant_id = g.id)
              AND NOT EXISTS (SELECT 1 FROM p032_v1.task_step
                              WHERE task_id = t.id AND (id <> :step OR step_key <> :action))
        )
    """), params)
    if not authorized:
        return False

    rows = conn.execute(text("""
        SELECT gi.scope_id, gi.scope_kind, gi.base_rev,
               s.current_rev = gi.base_rev AND d.allowed
               AND d.valid_from <= statement_timestamp()
               AND (d.valid_until IS NULL OR statement_timestamp() < d.valid_until) AS valid
        FROM p032_v1.grant_identity gi
        JOIN p032_v1.identity_scope s ON s.id = gi.scope_id
        JOIN p032_v1.identity_decision d ON d.scope_id = gi.scope_id AND d.rev = gi.base_rev
        WHERE gi.grant_id = :grant
    """), params).all()
    return all(row.valid for row in rows) and {
        GrantBasis(row.scope_id, row.scope_kind, row.base_rev) for row in rows
    } == task.basis


def claim(conn: Connection, task: AcceptedTask, recovery: UUID, attempt: UUID, revision: int, *,
          admissions=False) -> bool:
    """Reserve the writer. The caller must commit before dispatching any work."""
    if not lock_authorized(conn, task, recovery, admissions=admissions):
        return False
    params = dict(task=task.task, step=task.step, recovery=recovery, attempt=attempt, rev=revision)
    updated = conn.execute(text("""
        UPDATE p032_v1.task SET status = 'running', revision = revision + 1
        WHERE id = :task AND status = 'queued' AND revision = :rev
          AND ready_at <= statement_timestamp()
          AND NOT EXISTS (SELECT 1 FROM p032_v1.attempt WHERE step_id = :step AND can_write)
    """), params)
    if updated.rowcount != 1:
        return False
    conn.execute(text("""
        INSERT INTO p032_v1.attempt (id, step_id, recovery_id, try_no, can_write)
        SELECT :attempt, :step, :recovery, COALESCE(MAX(try_no), 0) + 1, true
        FROM p032_v1.attempt WHERE step_id = :step
    """), params)
    return True


def finish(conn: Connection, task: AcceptedTask, recovery: UUID, attempt: UUID, revision: int) -> bool:
    """Only finish a current, authorized rehearsal. No model output is published."""
    if not lock_authorized(conn, task, recovery):
        return False
    changed = conn.execute(text("""
        WITH released AS (
            UPDATE p032_v1.attempt SET can_write = false
            WHERE id = :attempt AND step_id = :step AND recovery_id = :recovery AND can_write
              AND EXISTS (SELECT 1 FROM p032_v1.task
                          WHERE id = :task AND status = 'running' AND revision = :rev)
            RETURNING id
        )
        UPDATE p032_v1.task SET status = 'succeeded', revision = revision + 1
        WHERE id = :task AND EXISTS (SELECT 1 FROM released)
    """), dict(task=task.task, step=task.step, recovery=recovery, attempt=attempt, rev=revision))
    return changed.rowcount == 1
