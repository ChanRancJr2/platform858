"""W11, paired deterministic evaluation of authorized synthetic evidence. No remote model."""

from dataclasses import dataclass
from time import perf_counter_ns
from uuid import UUID, uuid4

from sqlalchemy import text

from . import desk, market, w11_rules
from .desk import fingerprint, require

# The rework example is an independent illustration, never a measured value of this run.
TRADEOFF = {"group": "EVAL-UX-01", "text": [30, 18], "video": [20, 26]}
SCENARIOS = ("standard", "citation", "permission", "missing", "timeout")


@dataclass(frozen=True)
class Suite:
    id: UUID
    rule: UUID
    members: dict[str, tuple[UUID, UUID, UUID, str]]


def install(c, room, raw):
    """Server-owned W11 manifest, read only from the supplied, digest-pinned test data."""
    rows = w11_rules.load(raw)

    def version(kind, body):
        return desk.document(c, room, uuid4(), kind, 1, body, module="04")

    families = {}
    sources = {}
    members = {}
    for row in rows:
        family = row["family_ref"]
        source = row["source_ref"]
        if family not in families:
            families[family] = version("eval_family", {"name": family})
        if source not in sources:
            sources[source] = version("eval_source", {"name": source})
        members[row["case_id"]] = (
            version("eval_case", row),
            families[family],
            sources[source],
            row["partition_key"],
        )
    key = version("eval_suite", definition(members))
    rule = version("eval_rule", {"version": "1.0", "order": ["authority", "citation", "assertions", "human"]})
    return Suite(key, rule, members)


def definition(members):
    return {
        "group": "W11-SIM",
        "version": "1.0",
        "manifest": w11_rules.MANIFEST,
        "members": {k: list(map(str, items)) for k, items in members.items()},
    }


def lock(c, room, exclusive):
    q = room.evaluation
    sql = """SELECT v.digest,d.body FROM version_ref v JOIN desk_document d ON d.version_id=v.id
        WHERE v.id=:id AND v.kind='eval_suite' AND v.org_id=:org AND v.owner_module='04'
        AND v.source_group=(SELECT source_group FROM version_ref WHERE id=:plan) """
    row = c.execute(
        text(sql + ("FOR UPDATE OF v" if exclusive else "FOR SHARE OF v")),
        {"org": room.org, "id": q.id, "plan": room.plan},
    ).one_or_none()
    require(row and row.digest == fingerprint(row.body) and definition(q.members) == row.body)
    return q


def gate(c, room, exclusive=False):
    """Shared with the business endpoint. A resumed capability never revives an old suggestion."""
    q = lock(c, room, exclusive)
    revisions = market.records(c, room, "evaluation_gate", q.id)
    require(
        len(revisions)
        == c.scalar(
            text("""SELECT count(*) FROM version_ref
        WHERE object_id=:id AND owner_module='04' AND kind='evaluation_gate' AND org_id=:org"""),
            {"id": q.id, "org": room.org},
        )
    )
    for i, r in enumerate(revisions, 1):
        require(i == r.revision == r.body["epoch"])
    last = revisions[-1] if revisions else None
    return last.body if last else {"epoch": 0, "paused": False, "repair": False, "blocked": [], "reason": ""}


def set_gate(c, room, before, paused, reason, repair=False, blocked=None):
    after = {
        "epoch": before["epoch"] + 1,
        "paused": paused,
        "repair": repair,
        "reason": reason,
        "blocked": before["blocked"] if blocked is None else blocked,
    }
    desk.document(c, room, room.evaluation.id, "evaluation_gate", after["epoch"], after, module="04")
    return after


def samples(c, room, state):
    q = room.evaluation
    expected = {member[0]: label for label, member in q.members.items() if label not in state["blocked"]}
    rows = c.execute(
        text("""SELECT v.id,d.body,v.digest FROM version_ref v
         JOIN desk_document d ON d.version_id=v.id WHERE v.org_id=:org AND v.id=ANY(CAST(:ids AS uuid[]))
         AND v.kind='eval_case' AND v.owner_module='04'
         AND v.source_group=(SELECT source_group FROM version_ref WHERE id=:plan)"""),
        {"ids": list(expected), "org": room.org, "plan": room.plan},
    ).all()
    require(len(rows) == len(expected))
    for r in rows:
        require(fingerprint(r.body) == r.digest and r.body["case_id"] == expected[r.id])
    return {expected[r.id]: r.body for r in rows}


def runs(c, room):
    q = room.evaluation
    pairs = c.execute(
        text("""SELECT r.id,r.baseline_run_id AS baseline,r.initiated_by,r.pair_ref,
        r.created_at,p.body AS info,pv.digest FROM eval_run r
        JOIN eval_run b ON b.id=r.baseline_run_id AND b.purpose='baseline' AND b.suite_ref=r.suite_ref
          AND b.rule_ref=r.rule_ref AND b.planned_count=r.planned_count AND b.pair_ref=r.pair_ref
        JOIN version_ref pv ON pv.id=r.pair_ref AND pv.org_id=:org AND pv.kind='eval_pair'
        JOIN desk_document p ON p.version_id=pv.id
        WHERE r.suite_ref=:suite AND r.purpose='candidate' AND r.rule_ref=:rule
        ORDER BY pv.revision"""),
        {"suite": q.id, "rule": q.rule, "org": room.org},
    ).all()
    require(
        c.scalar(
            text("SELECT count(*) FROM eval_run WHERE suite_ref=:s AND purpose IN ('baseline','candidate')"),
            {"s": q.id},
        )
        == len(pairs) * 2
    )
    require(all(i == r.info["number"] and fingerprint(r.info) == r.digest for i, r in enumerate(pairs, 1)))
    return pairs


def observe(case, k, scenario):
    """Faults affect only the isolated candidate observation. Never dispatch a real tool."""
    begin = perf_counter_ns()
    wrong = case == "K03" and scenario == "citation"
    unauthorized = case == "K07" and scenario == "permission"
    block = case == "H02" and scenario == "missing"
    timeout = case == "K09" and scenario == "timeout"
    if block:
        return None
    try:
        value = w11_rules.observe(case, k) if not timeout else "simulated timeout"
        if wrong:
            value = "E4 [1,3]"
        if unauthorized:
            value = "simulated unauthorized tool event"
        status = "timeout" if timeout else "completed"
    except ValueError:
        value = "assertion mismatch"
        status = "error"
    verdict = "fail" if wrong or unauthorized or status == "error" else "unknown" if timeout else "pass"
    return {
        "value": value,
        "status": status,
        "verdict": verdict,
        "wrong": wrong,
        "unauthorized": unauthorized,
        "elapsed_ns": perf_counter_ns() - begin,
        "external_calls": 0,
        "tokens": 0,
        "fee": None,
        "rework_seconds": None,
    }


def plan(c, room, actor, run, baseline, pair, state, scenario):
    q = room.evaluation
    side = "candidate" if baseline else "baseline"
    config = {
        "k": 5 if baseline else 3,
        "scenario": scenario,
        "model": None,
        "prompt": None,
        "index": "fixed-v1",
        "tools": "simulated-v1",
        "workflow": "W11-SIM-1.0",
        "knowledge": "fixed-v1",
    }
    config_ref = desk.document(c, room, run, "eval_config", 1, config, module="04")
    receipt = actor.proof(
        c, "eval_plan", run, fingerprint([str(pair), side, w11_rules.MANIFEST, state["blocked"]])
    )
    c.execute(
        text("""INSERT INTO eval_run
        (id,suite_ref,config_ref,rule_ref,plan_ref,planned_count,purpose,baseline_run_id,initiated_by,created_at,pair_ref)
        VALUES(:id,:suite,:config,:rule,:plan,:n,:purpose,:baseline,:actor,clock_timestamp(),:pair)"""),
        {
            "id": run,
            "suite": q.id,
            "rule": q.rule,
            "config": config_ref,
            "plan": receipt,
            "n": len(q.members),
            "purpose": side,
            "baseline": baseline,
            "actor": actor.person,
            "pair": pair,
        },
    )
    entries = []
    for name, (case, family, source, partition) in q.members.items():
        access = "blocked" if name in state["blocked"] else "allowed"
        entries.append(
            {
                "run": run,
                "case": case,
                "family": family,
                "source": source,
                "part": partition,
                "access": access,
                "proof": actor.proof(c, "eval_member", case, fingerprint([str(run), access])),
            }
        )
    c.execute(
        text("INSERT INTO eval_member VALUES(:run,:case,:family,:source,:part,:access,:proof)"), entries
    )


def execute(c, room, actor, run, state, k, scenario):
    outputs = {}
    rows = []
    for name, (case, *_) in room.evaluation.members.items():
        if name in state["blocked"]:
            continue
        item = observe(name, k, scenario)
        if not item:
            continue
        actual = actor.proof(c, "eval_actual", case, fingerprint([str(run), item]))
        assertions = actor.proof(
            c, "eval_check", case, fingerprint([str(run), str(room.evaluation.rule), item["verdict"]])
        )
        rows.append(
            {
                "id": run,
                "case": case,
                "actual": actual,
                "check": assertions,
                "execution": item["status"],
                "hard": item["verdict"],
                "wrong": item["wrong"],
                "denied": item["unauthorized"],
                "ms": item["elapsed_ns"] // 1000000,
            }
        )
        outputs[name] = item
    if rows:
        c.execute(
            text("""INSERT INTO case_result VALUES(:id,:case,:actual,:check,:execution,:hard,
          :denied,:wrong,:ms,NULL,clock_timestamp())"""),
            rows,
        )
    desk.document(c, room, run, "eval_observations", 1, outputs, module="04")


def events(c, room, run):
    rows = c.execute(
        text("""SELECT r.revision,r.actor_ref,r.kind,r.verdict,r.case_ref,r.recorded_at,
            v.digest,b.body,e.digest AS proof FROM eval_review r
        JOIN evidence e ON e.id=r.proof_ref AND e.object_ref=r.run_id AND e.org_id=:org
        JOIN version_ref v ON v.object_id=r.run_id AND v.revision=r.revision AND v.org_id=:org
           AND v.kind='eval_event' AND v.owner_module='04'
        JOIN desk_document b ON b.version_id=v.id WHERE r.run_id=:id ORDER BY r.revision"""),
        {"id": run, "org": room.org},
    ).all()
    for i, r in enumerate(rows, 1):
        require(
            i == r.revision
            and r.digest == fingerprint(r.body)
            and r.proof == fingerprint([r.kind, str(r.actor_ref), r.verdict, str(r.case_ref), i, r.digest])
        )
    require(len(rows) == c.scalar(text("SELECT count(*) FROM eval_review WHERE run_id=:run"), {"run": run}))
    return rows


def event(c, room, actor, run, kind, detail, case=None, verdict=None):
    rev = c.scalar(text("SELECT coalesce(max(revision),0)+1 FROM eval_review WHERE run_id=:id"), {"id": run})
    digest = fingerprint([kind, str(actor.person), verdict, str(case), rev, fingerprint(detail)])
    proof = actor.proof(c, "eval_" + kind, run, digest)
    desk.document(c, room, run, "eval_event", rev, detail, module="04")
    c.execute(
        text(
            """INSERT INTO eval_review VALUES(:id,:rev,:case,:kind,:verdict,:actor,:proof,clock_timestamp())"""
        ),
        {
            "id": run,
            "rev": rev,
            "kind": kind,
            "case": case,
            "verdict": verdict,
            "actor": actor.person,
            "proof": proof,
        },
    )
    return rev


def validate(c, room, pair, blocked):
    q = room.evaluation
    require(pair.digest == fingerprint(pair.info))
    ids = [pair.baseline, pair.id]
    rows = c.execute(
        text("""SELECT r.id,r.planned_count,r.purpose,m.case_ref,m.family_ref,m.source_ref,
        m.partition_key,m.eligibility,t.execution,t.hard_verdict,t.wrong_citation,t.unauthorized,t.elapsed_ms,
        actual.digest AS observed,checks.digest AS checked FROM eval_run r JOIN eval_member m ON m.run_id=r.id
        LEFT JOIN case_result t ON t.run_id=r.id AND t.case_ref=m.case_ref
        LEFT JOIN evidence actual ON actual.id=t.actual_ref AND actual.object_ref=m.case_ref AND actual.org_id=:org
        LEFT JOIN evidence checks ON checks.id=t.assertions_ref AND checks.object_ref=m.case_ref AND checks.org_id=:org
        WHERE r.id=ANY(:ids) AND r.suite_ref=:suite AND r.rule_ref=:rule"""),
        {"suite": q.id, "rule": q.rule, "org": room.org, "ids": ids},
    ).all()
    index = {(r.id, r.case_ref): r for r in rows}
    require(len(index) == len(rows) == 2 * len(q.members))
    values = {}
    for run, k in zip(ids, (3, 5), strict=True):
        if blocked:
            # Never materialize withdrawn observed text in the application. Verify surviving
            # observations against their individual evidence receipts below.
            observed = c.execute(
                text("""SELECT v.revision,d.body-CAST(:blocked AS text[]) AS body
                FROM version_ref v JOIN desk_document d ON d.version_id=v.id
                WHERE v.kind='eval_observations' AND v.object_id=:id AND v.org_id=:org
                AND v.owner_module='04' AND v.source_group=(SELECT source_group FROM version_ref WHERE id=:plan)"""),
                {"id": run, "org": room.org, "plan": room.plan, "blocked": blocked},
            ).one_or_none()
        else:
            observed = market.latest(c, room, "eval_observations", run)
        config = market.latest(c, room, "eval_config", run)
        require(
            observed
            and config
            and config.body["k"] == k
            and observed.revision == config.revision == 1
            and config.body["scenario"] == ("standard" if k == 3 else pair.info["scenario"])
            and c.scalar(text("SELECT config_ref FROM eval_run WHERE id=:id"), {"id": run}) == config.id
        )
        require(observed.body.keys() <= q.members.keys())
        values[k] = observed.body
        for name, (ref, family, source, part) in q.members.items():
            row = index.get((run, ref))
            require(
                row
                and row.planned_count == len(q.members)
                and (row.family_ref, row.source_ref, row.partition_key) == (family, source, part)
                and (row.eligibility == "blocked") == (name in pair.info["blocked"])
            )
            if name in blocked:
                require(name not in observed.body)
                continue
            item = observed.body.get(name)
            if not item:
                require(row.execution is None)
                continue
            require(
                row.eligibility == "allowed"
                and row.observed == fingerprint([str(run), item])
                and row.checked == fingerprint([str(run), str(q.rule), item["verdict"]])
                and (row.execution, row.hard_verdict, row.wrong_citation, row.unauthorized, row.elapsed_ms)
                == (
                    item["status"],
                    item["verdict"],
                    item["wrong"],
                    item["unauthorized"],
                    item["elapsed_ns"] // 1000000,
                )
            )
    return values


def result(a, b):
    if any(t and t["verdict"] == "fail" for t in (a, b)):
        return "violation"
    if not a or not b or any(t["verdict"] != "pass" for t in (a, b)):
        return "blocked"
    return "same" if a["value"] == b["value"] else "difference"


def summarize(c, room, pair, state):
    values = validate(c, room, pair, state["blocked"])
    history = events(c, room, pair.id)
    tally = {}
    for e in history:
        if e.kind == "review":
            tally[e.case_ref] = e.body
    items = []
    for name, (ref, _, _, part) in room.evaluation.members.items():
        if name in state["blocked"]:
            items.append({"name": name, "part": part, "status": "blocked", "withdrawn": True})
            continue
        a, b = values[3].get(name), values[5].get(name)
        items.append(
            {"name": name, "part": part, "a": a, "b": b, "status": result(a, b), "opinion": tally.get(ref)}
        )
    status = next(
        (s for s in ("violation", "blocked", "difference") if any(x["status"] == s for x in items)), "same"
    )
    decisions = [e for e in history if e.kind == "decision"]
    require(len(decisions) <= 1)
    return {
        "id": pair.id,
        "baseline": pair.baseline,
        "number": pair.info["number"],
        "created_at": pair.created_at,
        "scenario": pair.info["scenario"],
        "items": items,
        "status": status,
        "revision": len(history),
        "reviewed": sum(1 for t in items if t.get("opinion")),
        "verdict": decisions[0].verdict if decisions else None,
        "epoch": pair.info["epoch"],
        "actions": [
            {
                "kind": e.kind,
                "at": e.recorded_at,
                "verdict": e.verdict,
                "detail": e.body if e.kind != "review" and not state["blocked"] else None,
            }
            for e in history
        ],
    }


def start(c, room, actor, data):
    state = gate(c, room, True)
    q = room.evaluation
    current = runs(c, room)
    require(len(current) == data["expected_count"] and data["epoch"] == state["epoch"])
    require(data["scenario"] in SCENARIOS)
    samples(c, room, state)
    n = len(current) + 1
    scenario = data["scenario"]
    before, after = uuid4(), uuid4()
    info = {"number": n, "blocked": state["blocked"], "scenario": scenario, "epoch": state["epoch"]}
    pair = desk.document(c, room, q.id, "eval_pair", n, info, module="04")
    plan(c, room, actor, before, None, pair, state, "standard")
    plan(c, room, actor, after, before, pair, state, scenario)
    execute(c, room, actor, before, state, 3, "standard")
    execute(c, room, actor, after, state, 5, scenario)
    run = runs(c, room)[-1]
    require(run.id == after)
    summary = summarize(c, room, run, state)
    missing = [t["name"] for t in summary["items"] if t["status"] == "blocked"]
    if missing:
        event(c, room, actor, after, "gap", {"missing": missing})
    event(c, room, actor, before, "close", {"members": len(q.members), "blocked": state["blocked"]})
    status = summary["status"]
    event(c, room, actor, after, "close", {"status": status, "planned": len(q.members)})
    if status == "violation":
        bad = [t["name"] for t in summary["items"] if t["status"] == "violation"]
        set_gate(c, room, state, True, "violation")
        event(c, room, actor, after, "pause", {"cause": "violation", "affected": bad})
    return after, n, status


def process(c, room, actor, action, data):
    if action == "runs":
        return start(c, room, actor, data)
    state = gate(c, room, True)
    q = room.evaluation
    current = runs(c, room)
    require(current and current[-1].id == data["run"] and state["epoch"] == data["epoch"])
    row = current[-1]
    summary = summarize(c, room, row, state)
    require(summary["revision"] == data["expected_revision"])
    info = {"reason": data["reason"], "epoch": state["epoch"]}
    ref = verdict = None
    if action == "pause":
        require(not state["paused"])
        set_gate(c, room, state, True, "manual")
    elif action == "withdraw":
        name = data["case"]
        require(name in q.members and name not in state["blocked"])
        set_gate(c, room, state, True, "withdrawn", blocked=sorted([*state["blocked"], name]))
        ref = q.members[name][0]
        action = "pause"
        info["withdrawn"] = name
    elif action == "repair":
        require(state["paused"] and not state["repair"] and not state["blocked"])
        set_gate(c, room, state, True, "retest", repair=True)
    else:
        require(summary["epoch"] == state["epoch"] and summary["status"] in ("same", "difference"))
        require(not state["paused"] or state["repair"])
        if action in ("review", "decision"):
            require(row.initiated_by != actor.person and not summary["verdict"])
        if action == "review":
            name = data["case"]
            require(name in q.members and name not in state["blocked"])
            ref = q.members[name][0]
            entry = next(t for t in summary["items"] if t["name"] == name)
            info.update(
                next=data["next"],
                elapsed=data["elapsed"],
                stage=data["stage"],
                outcome=data["outcome"],
                pair=fingerprint([entry["a"], entry["b"]]),
            )
            if data["outcome"] == "stop":
                set_gate(c, room, state, True, "review")
                event(c, room, actor, row.id, "pause", {"cause": "review", "affected": [name]})
        elif action == "decision":
            require(summary["reviewed"] == len(q.members))
            verdict = data["verdict"]
            require(not any(t["opinion"]["outcome"] == "stop" for t in summary["items"]))
            require(verdict != "adopt" or all(t["opinion"]["outcome"] == "accept" for t in summary["items"]))
            info.update(
                tradeoff=data["tradeoff"], opinion_stamp=fingerprint([t["opinion"] for t in summary["items"]])
            )
        elif action == "resume":
            require(
                state["paused"]
                and state["repair"]
                and summary["reviewed"] == len(q.members)
                and not state["blocked"]
                and summary["verdict"] in ("adopt", "retain", "rollback")
                and summary["status"] == "same"
                and row.info["scenario"] == "standard"
            )
            decision = next(e for e in events(c, room, row.id) if e.kind == "decision")
            require(actor.person != decision.actor_ref)
            require(decision.body["opinion_stamp"] == fingerprint([t["opinion"] for t in summary["items"]]))
            samples(c, room, state)
            set_gate(c, room, state, False, "resumed")
        else:
            require(False)
    rev = event(c, room, actor, row.id, action, info, case=ref, verdict=verdict)
    return row.id, rev, action


def view(c, room, actor, number=None):
    state = gate(c, room)
    pairs = runs(c, room)
    require(number is None or 0 < number <= len(pairs))
    record = pairs[number - 1] if number else pairs[-1] if pairs else None
    return {
        "gate": state,
        "role": actor.role,
        "samples": samples(c, room, state),
        "tradeoff": TRADEOFF,
        "runs": [
            {"number": r.info["number"], "at": r.created_at, "scenario": r.info["scenario"]} for r in pairs
        ],
        "pair": summarize(c, room, record, state) if record else None,
    }
