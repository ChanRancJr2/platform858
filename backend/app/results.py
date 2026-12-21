"""W09. Freeze verifiable, aggregate-only enrollment reports for one isolated marketing cohort."""

import csv
from dataclasses import replace
from io import StringIO
from uuid import uuid4

from sqlalchemy import text

from . import desk, enrollment, market
from .desk import fingerprint, require

GROUP = "MKT-01"
METRIC = "enrollment.v0.2"
CHANNELS = ("XHS", "WX", "ZH", "BL", "DY", "pending", "unknown")
COLUMNS = ("people", "paid", "refunded", "net")


def permitted(room, actor):
    m = room.market
    return (
        actor.org == room.org
        and actor.environment == room.environment
        and actor.role in ("analyst", "director", "editor")
        and {m.term, m.course} <= actor.assigned
    )


def rule_of(room):
    m = room.market
    return {
        "group": GROUP,
        "metric": METRIC,
        "term": str(m.term),
        "course": str(m.course),
        "issuer": str(m.issuer),
        "first": m.first.isoformat(),
        "after": m.after.isoformat(),
        "cutoff": m.cutoff.isoformat(),
        "applicants": sorted(str(r.case) for r in m.batch.values()),
        "works": {k: str(v.work) for k, v in room.slots.items()},
    }


def initialize(c, room):
    """Trusted, once-only installer. A report series has one immutable reporting definition."""
    m = room.market
    ref = desk.document(c, room, m.series, "market_rule", 1, rule_of(room), module="03")
    c.execute(
        text("INSERT INTO report_series VALUES(:id,:org,:metric,:plan,:rule,:group)"),
        {"id": m.series, "org": room.org, "metric": METRIC, "plan": room.plan, "rule": ref, "group": GROUP},
    )
    return replace(room, market=replace(m, rule=ref))


def verify_series(c, room):
    m = room.market
    rule = market.latest(c, room, "market_rule", m.series)
    require(rule and rule.id == m.rule and rule.body == rule_of(room))
    require(
        c.scalar(
            text("""SELECT id FROM report_series WHERE id=:id AND org_id=:org
           AND metric_key=:key AND source_group=:group AND scope_ref=:plan AND rule_ref=:rule"""),
            {
                "org": room.org,
                "key": METRIC,
                "id": m.series,
                "group": GROUP,
                "plan": room.plan,
                "rule": m.rule,
            },
        )
    )


def deliveries(c, room, until):
    m = room.market
    labels = {s.work: k for k, s in room.slots.items()}
    confirmed = c.execute(
        text("""SELECT DISTINCT ON (w.id) w.id AS work,f.id,f.delivery_id,f.occurred_at,f.revision
        FROM work w JOIN version_ref b ON b.id=w.brief_ref AND b.org_id=:org
        JOIN edition e ON e.work_id=w.id JOIN delivery d ON d.edition_id=e.id
        JOIN delivery_confirmation f ON f.delivery_id=d.id
        WHERE w.plan_ref=:plan AND f.occurred_at<:cutoff AND f.recorded_at<:until AND f.verdict='matched'
        ORDER BY w.id,f.revision DESC,f.id"""),
        {"cutoff": m.cutoff, "org": room.org, "plan": room.plan, "until": until},
    ).all()
    require(all(r.work in labels and r.occurred_at == m.publications[labels[r.work]] for r in confirmed))
    return {
        labels[r.work]: {
            "confirmation": str(r.id),
            "delivery": str(r.delivery_id),
            "revision": r.revision,
            "published": r.occurred_at.isoformat(),
        }
        for r in confirmed
    }


def collect(c, room, until):
    """Called under term lock. Every row belongs to a single registered applicant; no free joins."""
    m = room.market
    sent = deliveries(c, room, until)
    gaps = set()
    if len(sent) != len(room.slots):
        gaps.add("delivery")
    touched = market.contacts(c, room)
    facts = {
        "delivery": sent,
        "contacts": {},
        "consultation": {},
        "enrollment": {},
        "attribution": {},
        "ledger": {},
    }
    names = {slot.work: k for k, slot in room.slots.items()}
    people = c.execute(
        text("""SELECT id,prospect_id FROM enrollment_case
        WHERE org_id=:org AND term_id=:term AND course_id=:course"""),
        {"org": room.org, "term": m.term, "course": m.course},
    ).all()
    require(
        {p.id for p in people} == {x.case for x in m.batch.values()}
        and len({p.prospect_id for p in people}) == len(m.batch)
    )
    for record in people:
        case = record.id
        key = str(case)
        _, expected = m.by_case(case)
        links = [r for r in touched.values() if r.owner == case]
        if {r.id for r in links} != set(expected.contacts):
            gaps.add("identity")
        facts["contacts"][key] = [
            {"id": str(r.id), "revision": r.revision, "occurred": r.occurred_at.isoformat()} for r in links
        ]
        consultation = market._consult(c, record.prospect_id)
        if consultation:
            if not links or any(r.consultation != consultation.id for r in links):
                gaps.add("identity")
            facts["consultation"][key] = str(consultation.id)
        for kind in ("enrollment", "attribution"):
            decision = market.decision(c, case, kind)
            if not decision or decision.recorded_at >= until:
                if kind == "attribution":
                    gaps.add("attribution")
                continue
            value = {"id": str(decision.id), "revision": decision.revision, "outcome": decision.outcome}
            if kind == "attribution":
                label = names.get(decision.work_id)
                channel = decision.channel or decision.outcome
                require(
                    channel in CHANNELS
                    and (not decision.work_id or label in expected.sources and label.split("-")[0] == channel)
                )
                require(
                    (decision.outcome == "confirmed" and label)
                    or (
                        decision.outcome == "channel"
                        and not label
                        and channel in {s.split("-")[0] for s in expected.sources}
                    )
                    or (decision.outcome in ("pending", "unknown") and not label and not decision.channel)
                )
                value.update(channel=channel, work=label)
            facts[kind][key] = value
        posted = [
            r
            for r in market.account_rows(c, room, case)
            if r.occurred_at < m.cutoff and r.recorded_at < until
        ]
        expected_payments = {r.number: r for r in expected.receipts if r.when < m.cutoff}
        if set(expected_payments) != {p.original_no for p in posted}:
            gaps.add("ledger")
        for r in posted:
            slip = expected_payments.get(r.original_no)
            require(
                slip
                and (r.cents, r.occurred_at, r.direction)
                == (slip.cents, slip.when, "refund" if slip.original else "in")
            )
        facts["ledger"][key] = [
            {
                "id": str(r.entry),
                "voucher": str(r.id),
                "cents": r.cents,
                "direction": r.direction,
                "occurred": r.occurred_at.isoformat(),
            }
            for r in posted
        ]
        if any(not x.reviewer_id for x in market._conflicts(c, room, case)):
            gaps.add("conflict")
    return facts, sorted(gaps)


def summarize(facts, labels):
    def money():
        return dict.fromkeys(COLUMNS, 0)

    channels = {k: money() for k in CHANNELS}
    works = {k: money() for k in sorted(labels)}
    total = money()
    converted = 0
    for key, entries in facts["ledger"].items():
        income = sum(p["cents"] for p in entries if p["direction"] == "in")
        refunds = sum(p["cents"] for p in entries if p["direction"] == "refund")
        require(0 <= refunds <= income)
        registered = facts["enrollment"].get(key, {}).get("outcome") == "confirmed"
        people = int(registered and income > refunds)
        converted += people * int(key in facts["consultation"])
        attr = facts["attribution"][key]
        targets = [total, channels[attr["channel"]]]
        if attr["work"]:
            targets.append(works[attr["work"]])
        for target in targets:
            target["people"] += people
            target["paid"] += income
            target["refunded"] += refunds
            target["net"] += income - refunds
    require(all(sum(row[k] for row in channels.values()) == total[k] for k in COLUMNS))
    return {
        "total": total,
        "channels": channels,
        "works": works,
        "converted": converted,
        "contacts": sum(map(len, facts["contacts"].values())),
        "reached": sum(bool(x) for x in facts["contacts"].values()),
        "consulted": len(facts["consultation"]),
        "delivered": len(facts["delivery"]),
    }


def archive(c, room):
    m = room.market
    verify_series(c, room)
    rows = c.execute(
        text("""SELECT s.id,s.revision,s.record_end,s.built_at,s.business_end,s.result_ref,
            v.digest,b.body,e.digest AS publication FROM report_snapshot s
        JOIN version_ref v ON v.id=s.result_ref AND v.org_id=:org AND v.object_id=s.series_id
            AND v.kind='market_result' AND v.revision=s.revision AND v.owner_module='03'
        JOIN desk_document b ON b.version_id=v.id
        JOIN evidence e ON e.id=s.publication_ref AND e.environment_ref=:env AND e.org_id=:org
            AND e.object_ref=s.id AND e.kind='freeze_market'
        WHERE s.series_id=:series AND s.rule_ref=:rule AND s.source_group=:group ORDER BY s.revision"""),
        {"org": room.org, "env": room.environment, "series": m.series, "rule": m.rule, "group": GROUP},
    ).all()
    require(
        len(rows)
        == c.scalar(text("SELECT count(*) FROM report_snapshot WHERE series_id=:id"), {"id": m.series})
    )
    for i, row in enumerate(rows, 1):
        require(
            row.revision == i
            and row.business_end == m.cutoff
            and row.digest == fingerprint(row.body)
            and row.publication == fingerprint([str(m.rule), i, row.digest])
        )
    return rows


def freeze(c, room, actor, data, _):
    m = room.market
    market.scope(c, room, exclusive=True)
    old = archive(c, room)
    require(len(old) == data["expected_revision"])
    revision = len(old) + 1
    until = c.scalar(text("SELECT clock_timestamp()"))
    facts, gaps = collect(c, room, until)
    require(not gaps)
    summary = summarize(facts, room.slots)
    ledger = enrollment.totals(c, actor, m.term, m.course)
    require(all(sum(getattr(row, k) for row in ledger) == summary["total"][k] for k in COLUMNS))
    stamp = fingerprint(facts)
    if old and old[-1].body["stamp"] == stamp:
        return old[-1].id, len(old), "unchanged"
    uid = uuid4()
    body = {"summary": summary, "stamp": stamp}
    ref = desk.document(c, room, m.series, "market_result", revision, body, module="03")
    proof = actor.proof(c, "freeze_market", uid, fingerprint([str(m.rule), revision, fingerprint(body)]))
    c.execute(
        text("""INSERT INTO report_snapshot VALUES
          (:id,:series,:rev,:prev,:group,:rule,:end,:until,clock_timestamp(),:ref,:proof)"""),
        {
            "id": uid,
            "series": m.series,
            "rev": revision,
            "prev": revision - 1 or None,
            "group": GROUP,
            "rule": m.rule,
            "end": m.cutoff,
            "until": until,
            "ref": ref,
            "proof": proof,
        },
    )
    for kind, projection in facts.items():
        source = desk.document(c, room, m.series, "market_" + kind, revision, projection, module="03")
        c.execute(
            text("INSERT INTO snapshot_source VALUES(:snap,:ref,:role)"),
            {"snap": uid, "ref": source, "role": kind},
        )
    return uid, revision, "frozen"


def replay(c, room, row):
    """Recover the exact restricted member versions, independent of later ledger changes."""
    sources = c.execute(
        text("""SELECT s.role_key AS role,d.body,v.digest FROM snapshot_source s
        JOIN version_ref v ON v.id=s.fact_ref AND v.object_id=:series AND v.revision=:rev AND v.org_id=:org
          AND v.owner_module='03' AND v.kind='market_'||s.role_key
          AND v.source_group=(SELECT source_group FROM version_ref WHERE id=:plan)
        JOIN desk_document d ON d.version_id=v.id WHERE s.snapshot_id=:snapshot"""),
        {
            "series": room.market.series,
            "rev": row.revision,
            "org": room.org,
            "snapshot": row.id,
            "plan": room.plan,
        },
    ).all()
    facts = {r.role: r.body for r in sources}
    require(
        len(sources) == len(facts) == 6
        and all(fingerprint(r.body) == r.digest for r in sources)
        and fingerprint(facts) == row.body["stamp"]
    )
    summary = summarize(facts, room.slots)
    require(summary == row.body["summary"])
    return summary


def current(c, room, rows):
    facts, gaps = collect(c, room, c.scalar(text("SELECT clock_timestamp()")))
    return gaps, bool(rows and not gaps and rows[-1].body["stamp"] == fingerprint(facts))


def audit(c, actor, action, subject, scope):
    proof = actor.proof(c, action, subject, fingerprint(scope))
    c.execute(
        text("""INSERT INTO audit_record VALUES
        (gen_random_uuid(),:person,:action,:subject,:proof,clock_timestamp())"""),
        {"person": actor.person, "action": action, "subject": subject, "proof": proof},
    )


def read(c, room, actor):
    from . import retrospective

    m = room.market
    market.scope(c, room, exclusive=True)
    rows = archive(c, room)
    gaps, fresh = current(c, room, rows)
    data = [
        {
            "revision": r.revision,
            "record_end": r.record_end,
            "built_at": r.built_at,
            "summary": replay(c, room, r),
        }
        for r in rows
    ]
    allowed = actor.role == "analyst" and m.export_scope in actor.assigned
    exports = []
    if allowed and fresh:
        exports = [
            str(r.id)
            for r in market.records(c, room, "aggregate_export", m.series)
            if r.body["author"] == str(actor.person) and r.body["report"] == str(rows[-1].id)
        ]
    review = retrospective.read(c, room, actor)
    audit(c, actor, "results.view", m.term, [len(rows), review["revision"], actor.role])
    return {
        "role": actor.role,
        "group": GROUP,
        "metric": METRIC,
        "first": m.first,
        "after": m.after,
        "cutoff": m.cutoff,
        "rows": data,
        "gaps": gaps if actor.role == "analyst" else [],
        "current": fresh,
        "export": allowed,
        "download": exports[-1] if exports else None,
        "review": review,
    }


def csv_bytes(summary, revision):
    stream = StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(["合成组", "口径", "版本", "归属", "缴费报名人数", "实收分", "退款分", "净收分"])
    for label in (*CHANNELS, "total"):
        row = summary["total"] if label == "total" else summary["channels"][label]
        writer.writerow([GROUP, METRIC, revision, label, *(row[k] for k in COLUMNS)])
    return stream.getvalue().encode("utf-8-sig")


def prepare(c, room, actor, data, _):
    market.scope(c, room, exclusive=True)
    rows = archive(c, room)
    require(rows and len(rows) == data["expected_revision"] and current(c, room, rows)[1])
    report = rows[-1]
    summary = replay(c, room, report)
    handle, _ = market.annotate(
        c,
        room,
        actor,
        "aggregate_export",
        room.market.series,
        {"report": str(report.id), "summary": fingerprint(summary), "purpose": data["purpose"]},
    )
    return handle, report.revision, "prepared"


def download(c, room, actor, handle):
    market.scope(c, room, exclusive=True)
    receipt = next(
        (
            r
            for r in market.records(c, room, "aggregate_export", room.market.series)
            if r.id == handle and r.body["author"] == str(actor.person)
        ),
        None,
    )
    if not receipt:
        return None
    rows = archive(c, room)
    require(rows and str(rows[-1].id) == receipt.body["report"] and current(c, room, rows)[1])
    summary = replay(c, room, rows[-1])
    require(fingerprint(summary) == receipt.body["summary"])
    audit(c, actor, "results.download", handle, [str(rows[-1].id), "aggregate"])
    return csv_bytes(summary, len(rows))
