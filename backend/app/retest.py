"""Rebuild a paired-question cohort at two explicit cutoffs from an immutable export."""

from collections import Counter
from datetime import datetime

from .learning import InvalidBatch


def check(condition, reason="invalid_cohort"):
    if not condition:
        raise InvalidBatch(reason)


def time(value):
    try:
        stamp = datetime.fromisoformat(value)
    except (ValueError, TypeError) as exc:
        raise InvalidBatch("invalid_time") from exc
    check(stamp.utcoffset() is not None, "invalid_time")
    return stamp


def snapshot(
    items, corrections, *, group, version, round_id, learners, slots, slot, business_end, record_end
):
    """Only trust an explicitly scoped complete roster. A conflict invalidates the new snapshot."""
    check(business_end.utcoffset() is not None and record_end.utcoffset() is not None)
    check(slot in slots and len(slots) == len(set(slots)))
    rows = {}
    roster = set()
    decisions = set()
    answers = set()
    clocks = {}
    for item in items:
        check((item["group"], item["version"], item["round"]) == (group, version, round_id), "foreign_scope")
        who = (item["learner"], item["slot"])
        check(
            all(who) and who[1] in slots and who not in roster and item["item"] and item["item"] not in rows
        )
        roster.add(who)
        assigned = time(item["assigned_at"])
        check(assigned < business_end and assigned < record_end, "incomplete_roster")
        first = item["first_event"]
        decision = item["decision"]
        result = item["result"]
        if result == "missing":
            check(not first and not item["answered_at"] and not decision)
        else:
            check(first and first not in answers and result in ("correct", "wrong", "pending"))
            answers.add(first)
            check(assigned <= time(item["answered_at"]))
            check((result == "pending") == (not decision) and decision not in decisions)
            if decision:
                decisions.add(decision)
            if time(item["answered_at"]) >= min(business_end, record_end):
                decision, result = None, "missing"
            elif result != "pending":
                signed = time(item["signed_at"])
                check(time(item["answered_at"]) <= signed <= time(item["recorded_at"]))
                clocks[item["item"]] = (signed, time(item["recorded_at"]))
                if signed >= business_end or time(item["recorded_at"]) >= record_end:
                    decision, result = None, "pending"
        rows[item["item"]] = (who, first, decision, result)
    check(roster and roster == {(person, s) for person in learners for s in slots}, "incomplete_roster")
    original = rows.copy()
    messages, effects = {}, {}
    journal = []
    for message in corrections:
        check((message["group"], message["version"]) == (group, version), "foreign_scope")
        event, decision = message["event_id"], message["decision_id"]
        key = message["item"]
        check(event and decision and key in rows and decision not in decisions)
        signed, recorded = time(message["signed_at"]), time(message["recorded_at"])
        check(signed <= recorded)
        if recorded >= record_end or signed >= business_end:
            continue
        payload = (
            decision,
            key,
            message["first_event"],
            message["previous_decision"],
            message["result"],
            signed,
            recorded,
        )
        if event in messages:
            check(messages[event] == payload, "conflicting_event")
            journal.append("duplicate_event")
            continue
        messages[event] = payload
        if decision in effects:
            check(effects[decision] == payload, "conflicting_effect")
            journal.append("duplicate_effect")
            continue
        who, first, prev, old = rows[key]
        check(
            first
            and first == message["first_event"]
            and prev
            and prev == message["previous_decision"]
            and old in ("correct", "wrong")
            and message["result"] in ("correct", "wrong"),
            "wrong_predecessor",
        )
        check(signed >= clocks[key][0] and recorded >= clocks[key][1], "stale_time")
        clocks[key] = (signed, recorded)
        effects[decision] = payload
        rows[key] = (who, first, decision, message["result"])
        journal.append("apply")
    counts = Counter(outcome for (_, s), _, _, outcome in rows.values() if s == slot)
    assigned = sum(counts.values())
    submitted = assigned - counts["missing"]
    return {
        "assigned": assigned,
        "submitted": submitted,
        "missing": counts["missing"],
        "correct": counts["correct"],
        "wrong": counts["wrong"],
        "pending": counts["pending"],
        "journal": journal,
        "changed": sorted(k for k, row in rows.items() if row != original[k]),
        "business_end": business_end,
        "record_end": record_end,
    }
