"""W09 matched-window readouts. A separate, chronological simulator for MKT-REV-01."""

from datetime import datetime, timedelta

from . import market, windows
from .desk import fingerprint, require

LABELS = ("DY-A", "DY-B")
STAGES = ("unconfirmed", "initial", "missing", "stale", "extension")


def evidence(step):
    """Trusted fixture. The last frame is an explicit, independent maturity exercise."""
    first = datetime.fromisoformat("2026-12-07T10:00:00+08:00")
    second = first + timedelta(hours=48)
    as_of = first + timedelta(hours=(72, 72, 120, 121, 122)[step - 1])
    frame = []
    for n, start in enumerate((first, second)):
        # B's confirmation arrives two hours late. Count real occurrence, never inbox time.
        matched = n == 0 or step > 1
        until = start + timedelta(hours=72 if n == 0 or step == 5 else 24)
        valid = as_of + timedelta(hours=24) if step != 4 else as_of
        offsets = [0, 1, 2, 7, 23, 24, 25, 26, 27, 42, 65, 71] if n == 0 else [0, 1, 3, 6, 7, 12, 21]
        if n and step == 5:
            offsets += [24, 31, 68]
        touches = [(f"{n}-{k}", start + timedelta(hours=h)) for k, h in enumerate(offsets)]
        touches.extend(
            [touches[0], ("before", start - timedelta(seconds=1)), ("outside", start + timedelta(hours=72))]
        )
        frame.append(
            {
                "label": LABELS[n],
                "matched": matched,
                "occurred": start.isoformat() if matched else None,
                "received": (start + timedelta(hours=n * 2)).isoformat(),
                "through": until.isoformat(),
                "valid_until": valid.isoformat(),
                "cost": None,
                "consulted": [[p, t.isoformat()] for p, t in touches if t <= until],
            }
        )
    return {
        "group": "MKT-REV-01",
        "observation": as_of.isoformat(),
        "receipts": frame,
        "step": STAGES[step - 1],
    }


def compute(body):
    parse = datetime.fromisoformat
    at = parse(body["observation"])
    valid = []
    subjects = []
    cumulative = []
    for name, receipt in zip(LABELS, body["receipts"], strict=True):
        require(receipt["label"] == name)
        matched = receipt["matched"] and receipt["occurred"] and parse(receipt["received"]) <= at
        if not matched:
            valid.append(None)
            subjects.append({"label": name, "start": None, "through": None})
            cumulative.append(None)
            continue
        start = parse(receipt["occurred"])
        require(start <= parse(receipt["received"]))
        through = parse(receipt["through"])
        sample = windows.Observation(
            start,
            through,
            parse(receipt["valid_until"]),
            tuple((person, parse(t)) for person, t in receipt["consulted"]),
            receipt["cost"],
        )
        valid.append(sample)
        subjects.append({"label": name, "start": start.isoformat(), "through": through.isoformat()})
        hours = int((through - start).total_seconds() // 3600)
        cumulative.append({"hours": hours, "count": sample.count(hours, at)[1]})
    if all(valid):
        result = {str(h): v for h, v in windows.compare(*valid, at).items()}
    else:
        result = {
            str(h): {
                "states": [v.count(h, at)[0] if v else "unconfirmed" for v in valid],
                "counts": None,
                "cost_known": False,
            }
            for h in (24, 72)
        }
    return {
        "group": body["group"],
        "step": body["step"],
        "at": body["observation"],
        "subjects": subjects,
        "cumulative": cumulative,
        "windows": result,
    }


def history(c, room):
    records = market.records(c, room, "review_frame", room.market.review)
    require(len(records) <= len(STAGES))
    frames = []
    for i, row in enumerate(records, 1):
        require(row.revision == i and row.body["source"] == evidence(i))
        frame = compute(row.body["source"])
        require(row.body["result"] == frame)
        frames.append(frame)
    return frames


def read(c, room, actor):
    key = room.market.review
    frames = history(c, room)
    last = next((f for f in reversed(frames) if f["windows"]["24"]["counts"] is not None), None)
    idea = market.latest(c, room, "topic_idea", key)
    submitted = market.latest(c, room, "topic_proposal", key)
    decision = market.latest(c, room, "topic_choice", key)
    content = None
    if idea:
        content = {k: idea.body[k] for k in ("audience", "hypothesis", "variable")}
    return {
        "revision": len(frames),
        "frames": frames,
        "can_advance": len(frames) < len(STAGES),
        "last_valid": last["at"] if last else None,
        "idea": content,
        "idea_revision": idea.revision if idea else 0,
        "submitted": bool(submitted),
        "choice": decision.body["direction"] if decision else None,
    }


def act(c, room, actor, action, data):
    market.scope(c, room, exclusive=True)
    key = room.market.review
    frames = history(c, room)
    require(len(frames) == data["expected_revision"])
    if action == "advance":
        require(len(frames) < len(STAGES))
        source = evidence(len(frames) + 1)
        uid, rev = market.annotate(
            c, room, actor, "review_frame", key, {"source": source, "result": compute(source)}
        )
        return uid, rev, "advanced"
    require(frames and frames[-1]["windows"]["24"]["counts"] is not None)
    last = frames[-1]
    idea = market.latest(c, room, "topic_idea", key)
    request = market.latest(c, room, "topic_proposal", key)
    require((idea.revision if idea else 0) == data["idea_revision"])
    detail = {"frame": len(frames), "digest": fingerprint(last), "group": last["group"]}
    if action == "idea":
        require(not request)
        uid, rev = market.annotate(
            c,
            room,
            actor,
            "topic_idea",
            key,
            {**detail, **{k: data[k] for k in ("hypothesis", "audience", "variable")}},
        )
        return uid, rev, "hypothesis"
    require(idea and last["windows"]["72"]["counts"] is not None)
    if action == "submit":
        require(not request and idea.body["author"] == str(actor.person))
        uid, rev = market.annotate(c, room, actor, "topic_proposal", key, dict(detail, idea=str(idea.id)))
        return uid, rev, "proposed"
    require(
        action == "choose"
        and request
        and request.body["idea"] == str(idea.id)
        and request.body["digest"] == fingerprint(last)
        and request.body["author"] != str(actor.person)
        and not market.latest(c, room, "topic_choice", key)
    )
    uid, rev = market.annotate(
        c,
        room,
        actor,
        "topic_choice",
        key,
        dict(detail, proposal=str(request.id), direction=data["direction"]),
    )
    return uid, rev, "chosen"
