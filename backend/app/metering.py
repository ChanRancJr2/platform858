"""Single authoritative output stream per simulated call. All amounts are integers."""
from dataclasses import dataclass
from typing import NamedTuple


@dataclass(frozen=True, order=True)
class Packet:
    seq: int
    amount: int
    final: bool = False

    def __post_init__(self):
        if (type(self.seq) is not int or not 1 <= self.seq <= 2**31 - 1
                or type(self.amount) is not int or not 0 <= self.amount < 2**63
                or type(self.final) is not bool):
            raise ValueError("invalid report")


class Usage(NamedTuple):
    charged: int
    actual: int | None
    state: str


def total(mode, reserved, packets):
    """Recompute after the task lock. Do not fill missing sequences with zeroes."""
    if mode not in {"cumulative", "delta", "final"} or type(reserved) is not int or reserved <= 0:
        raise ValueError("invalid stream")
    rows = sorted(set(packets))
    if not rows:
        return Usage(reserved, None, "pending")
    last = rows[-1]
    if (len({r.seq for r in rows}) != len(rows) or any(r.final for r in rows[:-1])
            or mode == "final" and (last.seq != 1 or not last.final)
            or mode == "cumulative" and any(a.amount > b.amount for a, b in zip(rows, rows[1:]))):
        return Usage(reserved, None, "conflict")
    amount = sum(r.amount for r in rows) if mode == "delta" else last.amount
    actual = amount if last.final and last.seq == len(rows) else None
    if amount > reserved:
        return Usage(amount, actual, "overrun")
    if actual is None:
        return Usage(reserved, None, "pending")
    return Usage(actual, actual, "settled")


class Cost(NamedTuple):
    calls: int
    input_bytes: int
    output_units: int

    def plus(self, other):
        return Cost(*(a+b for a, b in zip(self, other, strict=True)))


def fits(limits, used, request):
    return (len(limits) == len(used) == 2
            and all(type(n) is int and n > 0 for n in request)
            and all(value <= cap for limit, spent in zip(limits, used, strict=True)
                    for value, cap in zip(spent.plus(request), limit, strict=True)))


class Expense(NamedTuple):
    known_cents: int
    missing: frozenset[str]
    total_cents: int | None


def expenses(expected, receipts):
    """Reconcile a frozen execution roster with synthetic CNY receipts, never sum by amount."""
    groups = {"model", "export", "evaluation"}
    if not expected or not set(expected.values()) <= groups:
        raise ValueError("invalid execution roster")
    paid = {}
    for key, cents in receipts:
        if (key not in expected or type(cents) is not int or cents < 0
                or paid.setdefault(key, cents) != cents):
            raise ValueError("unmatched or conflicting receipt")

    def subtotal(kinds):
        keys = {key for key, group in expected.items() if group in kinds}
        missing = frozenset(keys - paid.keys())
        known = sum(paid[key] for key in keys if key in paid)
        return Expense(known, missing, None if missing else known)

    return {group: subtotal({group}) for group in groups} | {"business": subtotal({"model", "export"})}
