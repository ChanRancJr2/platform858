"""Private gateway accounting. Trusted receipts remain recordable after revocation."""
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text

from .metering import Cost, Packet, Usage, total


class Conflict(Exception):
    """Contradictory identity, receipt, or lifecycle evidence."""


@dataclass(frozen=True)
class Balance:
    limits: tuple[Cost, Cost]
    used: tuple[Cost, Cost]
    streams: dict[UUID, Usage]
    blocked: bool


def _lock(c, task, step):
    if (not c.in_transaction() or c.get_isolation_level() != "READ COMMITTED"
            or c.connection.driver_connection.autocommit):
        raise RuntimeError("READ COMMITTED transaction required")
    c.execute(text("SET LOCAL lock_timeout='3s'"))
    args = dict(task=task, step=step)
    if (not c.scalar(text("SELECT id FROM p032_v1.task WHERE id=:task FOR UPDATE"), args)
            or not c.scalar(text("""
                SELECT id FROM p032_v1.task_step WHERE id=:step AND task_id=:task FOR UPDATE
            """), args)):
        raise Conflict


def configure(c, task, step, task_limit: Cost, step_limit: Cost):
    """Set-once synthetic limits supplied by the trusted task owner."""
    _lock(c, task, step)
    if any(type(v) is not int or v <= 0 for v in (*task_limit, *step_limit)):
        raise ValueError("positive integer limits required")
    with c.begin_nested():
        c.execute(text("""
            INSERT INTO p032_v1.task_budget VALUES (:task,:calls,:input_bytes,:output_units)
            ON CONFLICT (task_id) DO NOTHING
        """), dict(task=task, **task_limit._asdict()))
        if tuple(c.execute(text("""
            SELECT calls,input_bytes,output_units FROM p032_v1.task_budget WHERE task_id=:task
        """), dict(task=task)).one()) != task_limit:
            raise Conflict
        c.execute(text("""
            INSERT INTO p032_v1.step_budget VALUES (:step,:task,:calls,:input_bytes,:output_units)
        """), dict(step=step, task=task, **step_limit._asdict()))


def balance(c, task, step):
    """Lock first, then read fresh detail. A missing hold must never look like free capacity."""
    _lock(c, task, step)
    args = dict(task=task, step=step)
    caps = c.execute(text("""
        SELECT t.calls,t.input_bytes,t.output_units,s.calls,s.input_bytes,s.output_units
        FROM p032_v1.task_budget t JOIN p032_v1.step_budget s USING(task_id)
        WHERE t.task_id=:task AND s.step_id=:step
    """), args).one_or_none()
    if not caps:
        raise Conflict
    rows = c.execute(text("""
        SELECT m.id,m.step_id,m.input_bytes,m.mode,m.output_limit,h.reserved,
               u.seq,u.amount,u.is_final
        FROM p032_v1.task_step s JOIN p032_v1.model_call m ON s.id=m.step_id
        LEFT JOIN p032_v1.budget_hold h ON h.call_id=m.id
        LEFT JOIN p032_v1.usage_entry u ON u.call_id=m.id
        WHERE s.task_id=:task
    """), args)
    calls, reports = {}, {}
    for row in rows:
        calls[row.id] = row
        if row.seq is not None:
            reports.setdefault(row.id, []).append(Packet(row.seq, row.amount, row.is_final))
    task_used = step_used = Cost(0, 0, 0)
    streams = {}
    blocked = False
    for key, row in calls.items():
        usage = total(row.mode, row.output_limit, reports.get(key, []))
        if row.reserved != row.output_limit:
            usage = Usage(max(row.output_limit, usage.charged), None, "missing_hold")
        streams[key] = usage
        blocked |= usage.state not in {"pending", "settled"}
        cost = Cost(1, row.input_bytes, usage.charged)
        task_used = task_used.plus(cost)
        if row.step_id == step:
            step_used = step_used.plus(cost)
    return Balance((Cost(*caps[:3]), Cost(*caps[3:])), (task_used, step_used), streams, blocked)


def lock_call(c, call):
    args = dict(call=call)
    ref = c.execute(text("""
        SELECT s.task_id,m.step_id FROM p032_v1.model_call m
        JOIN p032_v1.task_step s ON s.id=m.step_id WHERE m.id=:call
    """), args).one_or_none()
    if not ref:
        raise Conflict
    _lock(c, *ref)
    return ref


def events(c, call):
    return dict(c.execute(text("""
        SELECT kind,proof FROM p032_v1.call_event WHERE call_id=:call
    """), dict(call=call)).all())


def record_usage(engine, call, packet: Packet):
    """One authenticated fixture source. Keep contradictory reports, deduplicate exact replays."""
    with engine.begin() as c:
        ref = lock_call(c, call)
        if "started" not in events(c, call):
            raise Conflict
        c.execute(text("""
            INSERT INTO p032_v1.usage_entry(call_id,seq,amount,is_final)
            VALUES (:call,:seq,:amount,:final) ON CONFLICT DO NOTHING
        """), dict(call=call, **vars(packet)))
        return balance(c, *ref).streams[call]
