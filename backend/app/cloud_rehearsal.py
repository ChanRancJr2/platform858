"""Offline cost rehearsal only. No credentials, generic prompt, HTTP client or auto-fallback."""
from dataclasses import dataclass
from datetime import date
from uuid import UUID

from sqlalchemy import text

FIXTURE = "858-synthetic-ping-v1"


@dataclass(frozen=True)
class Plan:
    model: str = "qwen-flash"
    fixture: str = FIXTURE
    max_input: int = 2000
    max_output: int = 500


def estimate(plan):
    """Beijing, short standard requests, no thinking, tools, caching or batch."""
    if (type(plan) is not Plan or plan.model != "qwen-flash" or plan.fixture != FIXTURE
            or type(plan.max_input) is not int or not 1 <= plan.max_input <= 2000
            or type(plan.max_output) is not int or not 1 <= plan.max_output <= 500):
        raise ValueError("not a supported rehearsal")
    return (15 * plan.max_input + 150 * plan.max_output + 99) // 100


@dataclass(frozen=True)
class Budget:
    """Shared operator configuration in micro-CNY. No implicit permission to spend."""
    monthly: int
    warn_percent: int
    stop_percent: int

    def __post_init__(self):
        if (any(type(n) is not int for n in (self.monthly, self.warn_percent, self.stop_percent))
                or not 0 < self.monthly < 2**63
                or not 0 < self.warn_percent <= self.stop_percent <= 100):
            raise ValueError("invalid budget")

    def status(self, used):
        if type(used) is not int or used < 0:
            raise ValueError("invalid spend")
        if used > self.monthly * self.stop_percent // 100:
            return "blocked"
        if used * 100 >= self.monthly * self.warn_percent:
            return "warn"
        return "ok"


def reserve(conn, action, plan, *, simulate=False):
    """Lab table only. Caller owns transaction. A previous action never obtains a second slot."""
    if simulate is not True or type(action) is not UUID:
        raise PermissionError
    ceiling = estimate(plan)
    month = conn.scalar(text("""SELECT date_trunc('month',
        statement_timestamp() AT TIME ZONE 'Asia/Shanghai')::date"""))
    assert isinstance(month, date)
    conn.execute(text("SELECT pg_advisory_xact_lock(858, 67)"))
    charged = conn.scalar(text("""SELECT COALESCE(sum(coalesce(paid,held)),0)
        FROM agent_lab.sim_spend WHERE period=:month OR paid IS NULL"""), {"month": month})
    policy = conn.execute(text("""SELECT monthly,warn_percent,stop_percent
        FROM agent_lab.sim_policy WHERE singleton FOR SHARE""")).one_or_none()
    if policy is None or Budget(*policy).status(int(charged) + ceiling) == "blocked":
        return False
    return bool(conn.scalar(text("""INSERT INTO agent_lab.sim_spend(action,period,held)
        VALUES (:key,:month,:amount) ON CONFLICT DO NOTHING RETURNING true"""),
        {"key": action, "month": month, "amount": ceiling}))


def settle(conn, action, actual):
    """Only confirmed, final synthetic receipts. Preserve the hold on unknowns."""
    if type(actual) is not int or actual < 0 or type(action) is not UUID:
        raise ValueError("invalid receipt")
    conn.execute(text("SELECT pg_advisory_xact_lock(858, 67)"))
    row = conn.execute(text("SELECT held,paid FROM agent_lab.sim_spend WHERE action=:key"),
                       {"key": action}).one_or_none()
    if row is None or row.paid not in (None, actual):
        raise ValueError("missing or conflicting receipt")
    conn.execute(text("UPDATE agent_lab.sim_spend SET paid=:amount WHERE action=:key"),
                 {"key": action, "amount": actual})
    return "overrun" if actual > row.held else "settled"
