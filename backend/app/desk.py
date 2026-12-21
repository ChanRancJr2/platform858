"""Rehearsal workflow. Only the server can register slots, source releases and assignments."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from hashlib import sha256
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from . import campaign, course_jobs, delivery_review, editorial, enrollment, sourcing
from . import market as business
from . import studio as production
from .impact import Adoption, InvalidRecord, seal_draft
from .materials import Permit, Scope, current, recheck_locked
from .media_review import convolution, parse_vtt

if TYPE_CHECKING:
    from . import academy as education
    from . import evaluation as quality


@dataclass(frozen=True)
class Release:
    locations: tuple[UUID, ...]
    label: str
    output: UUID | None = None
    digest: str | None = None
    video: bytes | None = field(default=None, repr=False)
    complete: bool = True
    charts: tuple[tuple[int, int], ...] = ()
    aspect: str = "9:16"
    subtitle: str | None = None
    duration_ms: int = 0


@dataclass(frozen=True)
class Slot:
    work: UUID
    scope: Scope
    permit: Permit
    trial: UUID
    releases: dict[str, Release]
    initial: dict[str, str]
    receipt_scenarios: tuple[str, ...] = ("match",)
    packet: sourcing.Packet | None = None


@dataclass(frozen=True)
class Intake:
    case: UUID
    issuer: UUID
    source: UUID
    vouchers: dict[str, tuple[int, datetime]]


@dataclass(frozen=True)
class MediaNotice:
    label: str
    job: course_jobs.Job
    recovery: UUID


@dataclass(frozen=True)
class Desk:
    engine: Engine
    org: UUID
    group: UUID
    plan: UUID
    environment: UUID
    # account -> role scope key, duty, assigned work or enrollment ids
    assignments: dict[UUID, tuple[UUID, str, frozenset[UUID]]]
    slots: dict[str, Slot]
    intake: Intake
    origin: str = ""
    notices: tuple[MediaNotice, ...] = ()
    sources: dict[UUID, sourcing.Packet] = field(default_factory=dict)
    studio: production.Studio | None = None
    market: business.Market | None = None
    evaluation: quality.Suite | None = None
    academy: education.Classroom | None = None

    def __post_init__(self):
        if self.academy and (
            not self.sources
            or not self.academy.students
            or any(key != student.person for key, student in self.academy.students.items())
            or any(lesson.scope.org != self.org for lesson in self.academy.lessons.values())
        ):
            raise ValueError("incomplete classroom scope")
        if self.evaluation and (not self.sources or not self.evaluation.members):
            raise ValueError("incomplete evaluation scope")
        if self.market:
            m = self.market
            if (
                not self.sources
                or not m.batch
                or set(m.publications) != set(self.slots)
                or not m.first < m.after <= m.cutoff
                or not all(p.tzinfo and p < m.cutoff for p in m.publications.values())
                or any(not set(i.sources) <= self.slots.keys() for i in m.batch.values())
            ):
                raise ValueError("incomplete reception scope")
        if self.studio:
            if not self.sources or not self.studio.tracks:
                raise ValueError("incomplete production configuration")
            for slot in self.slots.values():
                refs = self.studio.dependencies.get(slot.work)
                if (
                    refs is None
                    or not set(refs) <= self.studio.tracks.keys()
                    or slot.trial not in self.studio.recipes
                    or any(v.output for v in slot.releases.values())
                    and not refs
                ):
                    raise ValueError("incomplete production sources")
        if self.sources:
            for slot in self.slots.values():
                if (
                    not slot.packet
                    or self.sources.get(slot.scope.version) != slot.packet
                    or slot.scope.org != self.org
                ):
                    raise ValueError("incomplete source binding")

    def revision(self):
        try:
            with self.engine.begin() as c:
                c.execute(text("SET LOCAL statement_timeout='2s'"))
                c.execute(
                    text("""SELECT 1 FROM p032_v1.desk_document,p032_v1.desk_result,
                p032_v1.operation,p032_v1.work,p032_v1.delivery,p032_v1.ledger_entry,
                p032_v1.identity_decision,p032_v1.permit_scope LIMIT 0""")
                )
                if self.sources:
                    c.execute(
                        text(
                            "SELECT 1 FROM p032_v1.source_vote,p032_v1.service_result,p032_v1.editorial_suggestion,p032_v1.field_adoption LIMIT 0"
                        )
                    )
                if self.evaluation:
                    c.execute(
                        text(
                            "SELECT 1 FROM p032_v1.eval_run,p032_v1.eval_member,p032_v1.case_result,p032_v1.eval_review,p032_v1.eval_task LIMIT 0"
                        )
                    )
                if self.academy:
                    c.execute(
                        text("""SELECT 1 FROM p032_v1.exam,p032_v1.exam_member,p032_v1.exam_control,
                    p032_v1.paper_receipt,p032_v1.rubric_point,p032_v1.point_decision,p032_v1.grade_sign,
                    p032_v1.grade_item,p032_v1.appeal,p032_v1.answer_segment,p032_v1.answer_correction,
                    p032_v1.practice_item,p032_v1.practice_event,p032_v1.practice_decision,
                    p032_v1.receiver_event,p032_v1.receiver_effect,p032_v1.duty_receipt,p032_v1.candidate_version LIMIT 0""")
                    )
                return c.scalar(
                    text(
                        "SELECT version_num FROM public.platform858_revision WHERE version_num IN ('0009','0010','0011','0012')"
                    )
                )
        except SQLAlchemyError:
            return None


def fingerprint(value):
    return sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def require(condition):
    if not condition:
        raise InvalidRecord("unavailable or changed")


def visible(c, slot):
    if slot.packet is not None:
        return (
            slot.scope == slot.packet.scope
            and slot.permit == slot.packet.target
            and sourcing.active(c, slot.packet)
        )
    return current(c, slot.scope) == slot.permit


def selection_digest(slot, body):
    release = slot.releases.get(body.get("release"))
    if release is None:
        return None
    return fingerprint(
        [
            body,
            str(slot.trial),
            str(slot.scope.version),
            str(slot.permit.scope),
            slot.permit.rev,
            [str(loc) for loc in release.locations],
            str(release.output),
            release.digest,
            release.label,
            release.complete,
            release.aspect,
            charts(release),
            release.subtitle,
            release.duration_ms,
        ]
    )


def snapshot(c, desk, slot, *, lock=False, checked=None):
    args = {"work": slot.work, "org": desk.org, "plan": desk.plan}
    if lock:
        # Lock first, then re-read the entire state under a fresh statement snapshot.
        c.execute(text("SELECT id FROM work WHERE id=:work AND plan_ref=:plan FOR UPDATE"), args)
    row = (
        c.execute(
            text("""
        SELECT w.revision,w.channel,w.brief_ref brief_id,v.revision brief_revision,b.body brief,d.id draft,d.maker_id,p.body content,sel.digest selection_digest,v.digest brief_digest,
            s.id submission,e.id edition,a.id approval,a.accepted,r.note,
            t.id delivery,f.id confirmed,rc.id simulated
        FROM work w JOIN version_ref v ON v.id=w.brief_ref AND v.org_id=:org
        JOIN desk_document b ON b.version_id=v.id
        LEFT JOIN draft_version d ON d.work_id=w.id AND d.revision=w.revision
        LEFT JOIN desk_document p ON p.version_id=d.body_ref
        LEFT JOIN evidence sel ON sel.id=d.selection_ref AND sel.org_id=:org AND sel.kind='selection' AND sel.object_ref=d.id
        LEFT JOIN edition e ON e.draft_id=d.id AND e.work_id=w.id
        LEFT JOIN submission s ON s.edition_id=e.id
        LEFT JOIN approval a ON a.submission_id=s.id
        LEFT JOIN desk_result r ON r.resource_id=a.id AND r.work_id=w.id AND r.action='reviews'
        LEFT JOIN delivery t ON t.approval_id=a.id AND t.non_delivery_ref IS NULL
        LEFT JOIN delivery_confirmation f ON f.delivery_id=t.id
        LEFT JOIN LATERAL (
          SELECT z.id FROM evidence z WHERE z.object_ref=t.id AND z.kind='simulated_channel_receipt'
          AND z.org_id=:org AND z.issuer='simulation' AND NOT EXISTS (
              SELECT 1 FROM delivery_observation o WHERE o.delivery_id=t.id AND o.source_key='simulation'
              AND o.message_key=z.id::text)
          ORDER BY z.recorded_at,z.id LIMIT 1
        ) rc ON true
        WHERE w.id=:work AND w.plan_ref=:plan
        ORDER BY s.submitted_at DESC,a.revision DESC,f.revision DESC LIMIT 1
    """),
            args,
        )
        .mappings()
        .one_or_none()
    )
    if not row:
        return {"state": "new", "revision": 0}
    if bool(row.brief.get("binding")) != bool(slot.packet) or (
        slot.packet
        and row.brief["binding"] != (checked.binding if checked else fingerprint(sourcing.packet_body(c, slot.packet)))
    ):
        return {"state": "blocked", "revision": 0}
    if fingerprint(row.brief) != row.brief_digest or (
        row.draft
        and (
            not row.content
            or not row.selection_digest
            or row.selection_digest != selection_digest(slot, row.content)
        )
    ):
        return {"state": "blocked", "revision": 0}
    # A supplement advances both brief and work. A redirect retires the work only.
    if slot.packet and row.revision != row.brief_revision and not row.draft:
        change = delivery_review.redirected(c, desk, slot, row.revision)
        return change or {"state": "blocked", "revision": 0}
    state = (
        "confirmed"
        if row.confirmed
        else "unknown"
        if row.delivery
        else "signed"
        if row.accepted
        else "returned"
        if row.approval
        else "review"
        if row.submission
        else "draft"
        if row.draft
        else "needs_input"
        if row.brief.get("missing")
        else "brief"
    )
    return {
        k: v
        for k, v in dict(row, state=state).items()
        if k not in ("selection_digest", "brief_digest", "brief_revision")
    }


def charts(release):
    return [{"a": a, "b": b, "points": convolution(a, b)} for a, b in release.charts]


def catalog(c, desk, actor):
    items = []
    # Bind the full registered packet to this request. Do not share across actors or transactions.
    packets: dict[sourcing.Packet, sourcing.Approved | None] = {}
    allowed = set()
    for label, slot in sorted(desk.slots.items(), key=lambda pair: pair[1].permit.scope):
        if slot.work not in actor.assigned:
            continue
        base = {"label": label, "work": slot.work}
        checked = None
        if p := slot.packet:
            if slot.scope == p.scope and slot.permit == p.target:
                if p not in packets:
                    packets[p] = sourcing.approved(c, p)
                checked = packets[p]
            authorized = checked is not None
        else:
            authorized = visible(c, slot)
        if not authorized:
            items.append(dict(base, state="blocked", revision=0))
            continue
        allowed.add(slot.permit)
        row = snapshot(c, desk, slot, checked=checked)
        if row["state"] == "blocked":
            items.append(dict(base, **row))
            continue
        if slot.packet:
            base["source"] = sourcing.source_for(c, slot, row, checked=checked)
            if row["state"] in ("new", "needs_input"):
                row.pop("maker_id", None)
                items.append(dict(base, **row, history=[]))
                continue
            if row.get("draft"):
                base.update(
                    editorial.details(c, desk, slot, label, row, actor.role == "editor", source=base["source"])
                )
        own = row.pop("maker_id", None) == actor.person
        if row.get("edition"):
            own = own or bool(
                c.scalar(
                    text("SELECT 1 FROM edition_maker WHERE edition_id=:id AND person_id=:actor"),
                    {"id": row["edition"], "actor": actor.person},
                )
            )
        key = (row.get("content") or {}).get("release")
        releases = {
            name: {
                "label": r.label,
                "complete": r.complete,
                "playable": r.video is not None,
                "charts": charts(r),
                "aspect": r.aspect,
                "subtitle": r.subtitle,
            }
            for name, r in slot.releases.items()
        }
        history = (
            c.execute(
                text("""SELECT r.revision,r.state,r.note,r.recorded_at,r.action,
                 left(encode(sha256(convert_to(o.person_id::text||o.org_id::text,'UTF8')),'hex'),10) AS operator
            FROM desk_result r JOIN operation o ON o.id=r.operation_id
            WHERE r.work_id=:work AND r.plan_ref=:plan ORDER BY r.recorded_at,r.operation_id"""),
                {"work": slot.work, "plan": desk.plan},
            )
            .mappings()
            .all()
        )
        items.append(
            dict(
                base,
                **row,
                own=own,
                history=history,
                observations=delivery_review.observations(c, desk, row.get("delivery")),
                channels=delivery_review.choices(c, desk, actor, label) if row["state"] == "signed" else [],
                releases=releases,
                initial=slot.initial if actor.role == "editor" else None,
                complete=slot.releases[key].complete if key else False,
            )
        )
    # Shared locks prevent revocation races, but they cannot stop wall time.
    valid = recheck_locked(c, allowed)
    for i, item in enumerate(items):
        if desk.slots[item["label"]].permit not in valid:
            items[i] = {"label": item["label"], "work": item["work"], "state": "blocked", "revision": 0}
    return sorted(items, key=lambda v: list(desk.slots).index(v["label"]))


def document(c, desk, work, kind, revision, body, digest=None, *, module="01"):
    ref = uuid4()
    require(
        c.execute(
            text("""INSERT INTO version_ref
        SELECT :ref,:org,:module,:kind,:work,:revision,source_group,gen_random_uuid(),:digest,clock_timestamp()
        FROM version_ref WHERE id=:plan AND org_id=:org"""),
            {
                "org": desk.org,
                "ref": ref,
                "module": module,
                "kind": kind,
                "work": work,
                "revision": revision,
                "plan": desk.plan,
                "digest": digest or fingerprint(body),
            },
        ).rowcount
        == 1
    )
    c.execute(
        text("INSERT INTO desk_document VALUES(:ref,CAST(:body AS jsonb))"),
        {"ref": ref, "body": json.dumps(body, ensure_ascii=False)},
    )
    return ref


def seal(c, actor, slot, release, *, draft=None, media=None):
    target = uuid4()
    uses = []
    for pos, loc in enumerate(release.locations, 1):
        uid = uuid4()
        proof = actor.proof(
            c, "actual_use", uid, fingerprint([str(loc), str(slot.permit.scope), slot.permit.rev])
        )
        uses.append(Adoption(uid, "picture" if media else "copy", pos, slot.scope, slot.permit, loc, proof))
    digest = fingerprint([str(u.id) for u in uses])
    seal_draft(
        c,
        org=actor.org,
        purpose="admissions",
        audience=slot.scope.audience,
        draft=draft,
        media=media,
        target=target,
        manifest=actor.proof(c, "use_manifest", target, digest),
        checked=actor.proof(c, "use_check", target, digest),
        expected_count=len(uses),
        uses=tuple(uses),
    )


def save(c, desk, actor, slot, row, data):
    require(row["state"] in ("brief", "draft", "returned", "signed"))
    old = row.get("content") or slot.initial
    body = {**old, **data}
    require(body["release"] in slot.releases)
    release = slot.releases[body["release"]]
    if old["release"] != body["release"]:
        require("subtitle" not in data)
        body.pop("subtitle", None)
        if release.subtitle:
            body["subtitle"] = release.subtitle
    keys = {"title", "copy", "action", "release"}
    if release.subtitle:
        keys.add("subtitle")
        require("subtitle" in body)
        try:
            cues = parse_vtt(body["release"], "subtitle", body["subtitle"])
        except ValueError:
            raise InvalidRecord("invalid subtitle") from None
        require(cues[-1].span.end <= release.duration_ms)
    require(set(body) == keys)
    figures = charts(release)
    require(not figures or len(body["copy"].split("\n\n")) == len(figures))
    require(not row.get("draft") or old != body)
    rev = row["revision"] + int(bool(row.get("draft")))
    doc = document(c, desk, slot.work, "draft", rev, body)
    draft = uuid4()
    args = {
        "draft": draft,
        "work": slot.work,
        "rev": rev,
        "maker": actor.person,
        "body": doc,
        "selection": actor.proof(c, "selection", draft, selection_digest(slot, body)),
        "expected": row["revision"],
    }
    require(
        c.execute(text("UPDATE work SET revision=:rev WHERE id=:work AND revision=:expected"), args).rowcount
        == 1
    )
    c.execute(text("INSERT INTO draft_version VALUES(:draft,:work,:rev,:maker,:body,:selection)"), args)
    if desk.evaluation and row.get("draft"):
        # Editing an unrelated field must not strip provenance from an adopted field.
        carry = [k for k, v in body.items() if old.get(k) == v]
        c.execute(
            text("""INSERT INTO field_adoption
            SELECT work_id,suggestion_id,:next,field_key FROM field_adoption
            WHERE work_id=:work AND draft_id=:previous AND field_key=ANY(CAST(:keys AS text[]))"""),
            {"work": slot.work, "next": draft, "previous": row["draft"], "keys": carry},
        )
    seal(c, actor, slot, slot.releases[body["release"]], draft=draft)
    return draft, rev, "draft"


def submit(c, desk, actor, slot, row, data):
    require(row["state"] == "draft" and data["draft"] == row["draft"])
    body = row["content"]
    release = slot.releases[body["release"]]
    require(body.get("subtitle") == release.subtitle)
    video = release.output is not None
    final_body = dict(body, charts=charts(release))
    digest = release.digest if video else fingerprint(final_body)
    args = {
        "org": desk.org,
        "trial": production.gate(c, desk, slot),
        "work": slot.work,
        "media": None,
        "rev": row["revision"],
        "draft": row["draft"],
        "channel": row["channel"],
        "person": actor.person,
        "maker": row["maker_id"],
        "edition": uuid4(),
        "sid": uuid4(),
        "digest": digest,
        "fmt": "video" if video else "text",
    }
    trial = c.execute(
        text("""SELECT t.template_ref,t.aspect FROM trial_check t
        JOIN version_ref r ON r.id=t.template_ref AND r.org_id=:org
        WHERE t.id=:trial AND t.accepted AND t.format_key=:fmt"""),
        args,
    ).one_or_none()
    require(trial and trial.aspect == release.aspect)
    if release.video is not None:
        require(sha256(release.video).hexdigest() == digest)
    args["final"] = document(c, desk, slot.work, "final", row["revision"], final_body, digest)
    registered = production.approved_return(c, desk, slot, row, release) if video else None
    if registered:
        args["media"] = registered
    elif video:
        media = uuid4()
        args.update(
            product=uuid4(),
            template=trial.template_ref,
            aspect=trial.aspect,
            media=media,
            output=release.output,
            checked=actor.proof(c, "media_checked", media, digest),
        )
        c.execute(text("INSERT INTO media_product VALUES(:product,:work,:template)"), args)
        require(
            c.execute(
                text("""INSERT INTO media_version SELECT :media,:product,:rev,:aspect,:final,
            id,:checked FROM asset_version WHERE id=:output AND digest=:digest"""),
                args,
            ).rowcount
            == 1
        )
        seal(c, actor, slot, release, media=media)
    uses = c.execute(
        text("""SELECT t.id target,u.id FROM use_target t JOIN actual_use u ON u.target_id=t.id
        WHERE t.checked_ref IS NOT NULL AND (t.draft_version_id=:draft OR t.media_version_id=:media)
        ORDER BY t.id,u.pos"""),
        args,
    ).all()
    require(len(uses) == len(release.locations) * (2 if video else 1))
    args.update(
        playback=actor.proof(c, "desk_preflight", args["edition"], digest),
        count=len(uses),
        manifest=actor.proof(c, "submission", args["sid"], fingerprint([str(u.id) for u in uses])),
    )
    c.execute(
        text("INSERT INTO edition VALUES(:edition,:work,:channel,:draft,:media,:final,:playback,:trial)"),
        args,
    )
    # Every contributor to this work, including editors of superseded drafts.
    c.execute(
        text("""INSERT INTO edition_maker
        SELECT :edition,maker_id FROM draft_version WHERE work_id=:work UNION SELECT :edition,:person"""),
        args,
    )
    c.execute(
        text("""INSERT INTO submission VALUES(:sid,:edition,:channel,:manifest,:count,clock_timestamp())"""),
        args,
    )
    for i, u in enumerate(uses, 1):
        c.execute(
            text("INSERT INTO submission_item VALUES(:sid,:i,:target,:uid)"),
            dict(args, i=i, target=u.target, uid=u.id),
        )
    return args["sid"], row["revision"], "review"


def command(c, desk, actor, slot, label, action, body):
    row = snapshot(c, desk, slot, lock=True)
    rev = row["revision"]
    require(
        row["state"] not in ("blocked", "redirected")
        and visible(c, slot)
        and rev == body.pop("expected_revision")
    )
    if action == "briefs":
        require(rev == 0)
        channel, letter = label.split("-")
        body = sourcing.boundary(c, slot, body)
        brief = document(c, desk, slot.work, "brief", 1, body)
        c.execute(
            text("INSERT INTO work VALUES(:work,:brief,:plan,:channel,:n,1)"),
            {"work": slot.work, "brief": brief, "plan": desk.plan, "channel": channel, "n": ord(letter) - 64},
        )
        return brief, 1, "needs_input" if body.get("missing") else "brief"
    require(rev and row["channel"] == body.pop("channel"))
    if action == "redirects":
        return delivery_review.redirect(c, desk, actor, label, slot, row, body)
    if action == "supplements":
        return sourcing.supplement(c, desk, slot, row, body)
    if action in ("suggestions", "adoptions"):
        require(row.get("draft") and row["draft"] == body.pop("draft"))
        if action == "suggestions":
            return editorial.suggest(c, desk, actor, slot, label, row)
        return editorial.adopt(c, desk, actor, slot, row, body)
    if action == "drafts":
        require(row["draft"] == body.pop("draft"))
        return save(c, desk, actor, slot, row, body["patch"])
    if action in ("submissions", "deliveries"):
        require(not editorial.blocked_fields(c, desk, slot, row))
    if action == "submissions":
        return submit(c, desk, actor, slot, row, body)
    sid = row["submission"]
    require(sid and sid == body["submission"] and row["edition"] == body["edition"])
    reviewer = campaign.Operator(desk.org, actor.person, actor.role, frozenset([sid]), desk.environment)
    if desk.studio and (action == "deliveries" or (action == "reviews" and body["accepted"])):
        active = production.gate(c, desk, slot)
        require(
            c.scalar(
                text("SELECT 1 FROM edition WHERE id=:id AND trial_id=:trial"),
                {"id": row["edition"], "trial": active},
            )
        )
    if action == "reviews":
        require(row["state"] == "review")
        yes = body["accepted"]
        require(not yes or slot.releases[row["content"]["release"]].complete)
        if yes and slot.packet:
            c.execute(text("SELECT id FROM version_ref WHERE id=:id FOR NO KEY UPDATE"), {"id": desk.plan})
            require(not editorial.assessment(c, desk, slot, label, row)["issues"])
        decision = campaign.review(c, reviewer, sid, yes, fingerprint([body["position"], body["reason"]]))
        return decision, rev, "signed" if yes else "returned"
    if action == "deliveries":
        require(row["state"] == "signed" and row["approval"] == body["approval"])
        delivery, created = campaign.dispatch(c, reviewer, sid)
        require(created)
        # The isolated channel supplies observations. Never accept status, time or digest from clients.
        for i, scenario in enumerate(slot.receipt_scenarios):
            require(scenario in ("undated", "wrong_edition", "match"))
            c.execute(
                text("""INSERT INTO evidence
                SELECT gen_random_uuid(),:org,:env,'simulation','simulated_channel_receipt',d.id,
                  d.channel || '|' || (CASE WHEN :wrong THEN gen_random_uuid() ELSE d.edition_id END)::text
                    || '|' || s.digest,CASE WHEN :missing THEN NULL ELSE coalesce(CAST(:published AS timestamptz),clock_timestamp()) END,
                  clock_timestamp()+:n*interval '1 microsecond'
                FROM delivery d JOIN evidence s ON s.id=d.snapshot_ref WHERE d.id=:delivery"""),
                {
                    "org": actor.org,
                    "env": actor.environment,
                    "delivery": delivery,
                    "n": i,
                    "wrong": scenario == "wrong_edition",
                    "missing": scenario == "undated",
                    "published": desk.market.publications[label] if desk.market else None,
                },
            )
        return delivery, rev, "unknown"
    require(action == "checks" and row["state"] == "unknown" and row["delivery"] == body["delivery"])
    evidence = c.execute(
        text("""SELECT digest,occurred_at FROM evidence
        WHERE id=:id AND org_id=:org AND object_ref=:delivery AND environment_ref=:env
          AND kind='simulated_channel_receipt' AND issuer='simulation' FOR SHARE"""),
        {"id": body["evidence"], "org": actor.org, "delivery": row["delivery"], "env": actor.environment},
    ).one_or_none()
    require(evidence and row["simulated"] == body["evidence"])
    fields = evidence.digest.split("|")
    require(len(fields) == 3)
    try:
        edition = UUID(fields[1])
    except ValueError:
        raise InvalidRecord("bad receipt") from None
    status = campaign.reconcile(
        c,
        reviewer,
        sid,
        row["delivery"],
        str(body["evidence"]),
        fields[0],
        edition,
        fields[2],
        evidence.occurred_at,
    )
    return row["delivery"], rev, status


def intake_state(c, desk, actor):
    info = desk.intake
    args = {
        "org": actor.org,
        "case": info.case,
        "source": info.source,
        "plan": desk.plan,
        "issuer": info.issuer,
    }
    row = (
        c.execute(
            text("""SELECT
        EXISTS(SELECT 1 FROM work w JOIN edition e ON e.work_id=w.id JOIN delivery d ON d.edition_id=e.id
            JOIN delivery_confirmation f ON f.delivery_id=d.id
            WHERE w.id=:source AND w.plan_ref=:plan) published,
        (SELECT s.id FROM consultation s WHERE s.prospect_id=k.prospect_id LIMIT 1) consultation,
        EXISTS(SELECT 1 FROM case_decision WHERE case_id=k.id AND kind='enrollment' AND outcome='confirmed') enrolled,
        EXISTS(SELECT 1 FROM case_decision WHERE case_id=k.id AND kind='attribution' AND work_id=:source) attributed
        FROM enrollment_case k WHERE k.id=:case AND k.org_id=:org"""),
            args,
        )
        .mappings()
        .one()
    )
    vouchers = []
    net = 0
    for number, (cents, when) in info.vouchers.items():
        report = c.scalar(
            text("""SELECT r.resource_id FROM desk_result r
            WHERE r.case_id=:case AND r.plan_ref=:plan AND r.action='payments' AND r.note=:number"""),
            dict(args, number=number),
        )
        paid = c.scalar(
            text("""SELECT v.cents FROM voucher v JOIN ledger_entry l ON l.voucher_id=v.id
            WHERE v.case_id=:case AND v.namespace_id=:issuer AND v.original_no=:number AND l.action='accept'
              AND NOT EXISTS(SELECT 1 FROM ledger_entry back WHERE back.reverses=l.id)"""),
            dict(args, number=number),
        )
        net += paid or 0
        if actor.role == "cashier":
            vouchers.append(
                {"number": number, "report": report, "cents": cents, "when": when, "paid": bool(paid)}
            )
    return dict(row, case=info.case, vouchers=vouchers, net=net, people=int(row.enrolled and net > 0))


def receive(c, desk, actor, action, body):
    info = desk.intake
    args = {"case": info.case, "org": actor.org, "person": actor.person, "work": info.source}
    if action == "verify":
        c.execute(text("SELECT id FROM scope_object WHERE id=:issuer FOR UPDATE"), {"issuer": info.issuer})
    prospect = c.scalar(
        text("SELECT prospect_id FROM enrollment_case WHERE id=:case AND org_id=:org FOR UPDATE"), args
    )
    require(prospect)
    row = intake_state(c, desk, actor)
    if action == "consultations":
        require(not row["consultation"] and row["published"])
        consultation = uuid4()
        args.update(consultation=consultation, p=prospect)
        c.execute(text("INSERT INTO consultation VALUES(:consultation,:p,:person,1)"), args)
        for channel in ("dm", "wechat"):
            contact = uuid4()
            args.update(
                contact=contact,
                channel=channel,
                proof=actor.proof(c, "contact", contact, fingerprint([channel, str(info.source)])),
            )
            c.execute(
                text("INSERT INTO contact VALUES(:contact,:channel,:work,clock_timestamp(),:proof)"), args
            )
            c.execute(text("INSERT INTO contact_link VALUES(:contact,1,:p,:consultation,true,:proof)"), args)
        return consultation, 1, "consulted"
    if action in ("attribution", "enrollment"):
        require(row["consultation"] and row["consultation"] == body["consultation"])
        src = (info.source,) if action == "attribution" else ()
        decision = enrollment.confirm(
            c, actor, info.case, action, fingerprint([action, str(row["consultation"])]), sources=src
        )
        return decision, 1, "attributed" if src else "enrolled"
    voucher = next((v for v in row["vouchers"] if v["number"] == body["number"]), None)
    require(voucher and voucher["cents"] == body["cents"])
    digest = fingerprint([str(info.case), voucher["number"], voucher["cents"], voucher["when"].isoformat()])
    if action == "payments":
        require(not voucher["report"])
        report = actor.proof(c, "pending_receipt", info.case, digest)
        return report, 1, "registered"
    require(action == "verify" and body["payment"] == voucher["report"])
    require(
        c.scalar(
            text("""SELECT id FROM evidence WHERE id=:id AND object_ref=:case AND org_id=:org
        AND kind='pending_receipt' AND digest=:digest"""),
            dict(args, id=body["payment"], digest=digest),
        )
    )
    status, vid = enrollment.post(
        c, actor, info.case, info.issuer, voucher["number"], voucher["cents"], voucher["when"]
    )
    return vid or voucher["report"], 1, status
