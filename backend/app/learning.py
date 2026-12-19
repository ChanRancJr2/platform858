"""first.v1 applied to complete, single-learner exports from the trusted teaching service."""
from collections import Counter
from datetime import timedelta
from typing import Literal
from uuid import UUID

from pydantic import (AwareDatetime, BaseModel, ConfigDict, Field, StrictBool, StrictInt,
                      ValidationError)


class InvalidBatch(ValueError):
    pass


class Mark(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rev: StrictInt = Field(gt=0)
    signed: AwareDatetime
    recorded: AwareDatetime
    correct: StrictBool
    error: Literal["plot", "overlap", "piece", "shift", "other"] | None


class Attempt(BaseModel):
    model_config = ConfigDict(extra="forbid")
    learner: UUID
    skill: str
    task: str = Field(min_length=1)
    question: str = Field(min_length=1)
    seq: StrictInt = Field(gt=0)
    submitted: AwareDatetime
    recorded: AwareDatetime
    verified: StrictBool
    valid: StrictBool
    hint: Literal["none", "seen", "unknown"]
    marks: list[Mark]


def calculate(rows, learner, skill, end, recorded_before):
    if not isinstance(rows, list):
        raise InvalidBatch("invalid_export")
    events = {}
    for raw in rows:
        try:
            event = Attempt.model_validate(raw)
        except ValidationError:
            raise InvalidBatch("invalid_shape") from None
        if (event.learner, event.skill) != (learner, skill):
            raise InvalidBatch("foreign_scope")
        if event.submitted > event.recorded:
            raise InvalidBatch("invalid_time")
        previous = event.recorded
        for i, mark in enumerate(event.marks, 1):
            if (mark.rev != i or not event.submitted <= mark.signed <= mark.recorded
                    or mark.recorded < previous or mark.correct != (mark.error is None)):
                raise InvalidBatch("invalid_decision")
            previous = mark.recorded
        key = event.question, event.task, event.seq
        if events.setdefault(key, event) != event:
            raise InvalidBatch("conflicting_duplicate")

    first = {}
    sequence = {}
    for (question, task, seq), item in sorted(events.items()):
        previous = sequence.get((question, task))
        if (seq != (previous.seq + 1 if previous else 1)
                or previous and (previous.submitted > item.submitted or previous.recorded > item.recorded)):
            raise InvalidBatch("attempt_sequence")
        sequence[question, task] = item
        if item.recorded < recorded_before and item.valid:
            first.setdefault((question, task), item)

    errors = Counter()
    correct = 0
    for item in first.values():
        if not (item.verified and item.hint == "none" and
                end - timedelta(days=30) <= item.submitted < end):
            continue
        mark = next((m for m in reversed(item.marks) if m.recorded < recorded_before), None)
        if mark is None:
            continue
        if mark.correct:
            correct += 1
        else:
            errors[mark.error] += 1
    eligible = correct + sum(errors.values())
    return dict(eligible=eligible, correct=correct, errors=dict(errors),
                rate=correct / eligible if eligible else None, mastery=None)
