"""Deterministic checks over already annotated media and trusted control snapshots."""
from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class Span:
    source_version: str
    track: str
    start: int
    end: int

    def __post_init__(self):
        if (not self.source_version or not self.track or type(self.start) is not int
                or type(self.end) is not int or self.start >= self.end):
            raise ValueError("invalid interval")


def gaps(required: Span, selected: tuple[Span, ...]) -> tuple[tuple[int, int], ...]:
    """Return uncovered intervals in original coordinates. Adjacent clips share no duration."""
    cursor = required.start
    missing = []
    for part in sorted(selected, key=lambda x: x.start):
        if (part.source_version, part.track) != (required.source_version, required.track):
            continue
        if part.end <= cursor or part.start >= required.end:
            continue
        if part.start > cursor:
            missing.append((cursor, part.start))
        cursor = max(cursor, part.end)
    if cursor < required.end:
        missing.append((cursor, required.end))
    return tuple(missing)


@dataclass(frozen=True)
class Control:
    accepted: int
    current: int
    allowed: bool

    def permits(self):
        return (self.allowed is True and type(self.current) is int and type(self.accepted) is int
                and self.current == self.accepted > 0)


@dataclass(frozen=True)
class Lookup:
    """One ambiguity, with state supplied by the authoritative caller, no automatic retries."""
    control: Control
    eligible: frozenset[str]
    chosen: bool = False
    pending_call: str | None = None


def resolve(state: Lookup, tool: str, aliases: tuple[str, ...],
            lookup: Callable[[tuple[str, ...]], str]) -> tuple[str, str | None]:
    if not state.control.permits():
        return "denied", None
    if state.pending_call is not None:
        return "reconcile", state.pending_call
    if state.chosen:
        return "handoff", None
    if tool != "lookup_version" or len(set(aliases)) != len(aliases) or not state.eligible.issuperset(aliases):
        return "denied", None
    if not aliases:
        return "needs_input", None
    result = lookup(aliases)
    return ("verified", result) if result in aliases else ("handoff", None)
