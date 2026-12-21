"""Matched observation windows. No personally identifiable data in aggregate output."""

from dataclasses import dataclass
from datetime import datetime, timedelta


@dataclass(frozen=True)
class Observation:
    published: datetime
    through: datetime
    valid_until: datetime
    # Trusted upstream has already restricted attribution to verified, unique sources.
    consulted: tuple[tuple[str, datetime], ...]
    cost_cents: int | None = None

    def count(self, hours, as_of):
        if hours not in (24, 72) or self.published.tzinfo is None or as_of.tzinfo is None:
            raise ValueError("window")
        end = self.published + timedelta(hours=hours)
        if as_of < end:
            return "waiting", None
        if self.through < end or as_of < self.through:
            return "incomplete", None
        if as_of >= self.valid_until:
            return "stale", None
        return "ready", len({person for person, at in self.consulted if self.published <= at < end})


def compare(a, b, as_of):
    result = {}
    for hours in (24, 72):
        rows = [item.count(hours, as_of) for item in (a, b)]
        ready = all(state == "ready" for state, n in rows)
        result[hours] = dict(
            states=[state for state, n in rows],
            counts=[n for state, n in rows] if ready else None,
            cost_known=all(i.cost_cents is not None for i in (a, b)),
        )
    return result
