"""Bounded two-source editing desk. Synthetic receipts, no outbound services or file paths."""

from __future__ import annotations

from base64 import b64decode
from binascii import Error as BadBase64
from dataclasses import dataclass, field, replace
from hashlib import sha256
from uuid import UUID, uuid4

from sqlalchemy import text

from . import campaign, course_jobs, desk, progress
from .course import chapters, related
from .evidence_checks import Control, Span
from .materials import Permit, Scope, current
from .retrieval import Insufficient


@dataclass(frozen=True)
class Scene:
    start: int
    end: int
    title: str
    explanation: str
    widths: tuple[int, int]


@dataclass(frozen=True)
class Source:
    name: str
    job: course_jobs.Job
    recovery: UUID
    digest: str
    seconds: int
    scenes: tuple[Scene, ...]
    lines: tuple[tuple[int, int, str], ...]
    frames: dict[int, bytes] = field(repr=False)
    receipts: tuple[str, str]
    begin: int
    end: int
    clip: bytes | None = field(default=None, repr=False)


@dataclass(frozen=True)
class Recipe:
    id: UUID
    revision: int
    fmt: str
    aspect: str
    viewport: tuple[int, int, int, int]
    regions: tuple[tuple[int, int, int, int], ...]

    def profile(self):
        return {"format": self.fmt, "aspect": self.aspect, "viewport": self.viewport, "regions": self.regions}


@dataclass(frozen=True)
class External:
    product: UUID
    work: UUID
    before: str
    after: str
    scope: Scope
    permit: Permit


@dataclass(frozen=True)
class Studio:
    tracks: dict[str, Source]
    recipes: dict[UUID, Recipe]
    dependencies: dict[UUID, tuple[str, ...]]
    external: External

    def task(self, subject):
        return next((v for v in self.tracks.values() if v.job.task.task == subject), None)


def source_state(c, room, source):
    row = course_jobs.status(c, source.job, source.recovery)
    if (
        row.environment_ref != room.environment
        or row.duration_ms != source.seconds * 1000
        or not c.scalar(
            text("SELECT 1 FROM asset_version WHERE id=:version AND digest=:digest"),
            {"version": source.job.scope.version, "digest": source.digest},
        )
    ):
        raise Insufficient
    return row


def source_allowed(c, room, actor, source, account=None):
    task = source.job.task
    if (
        actor.person != task.person
        or actor.org != task.org
        or task.task not in actor.assigned
        or (account is not None and account != task.account)
    ):
        return False
    try:
        source_state(c, room, source)
        return True
    except Insufficient:
        return False


def _attempts(c, source):
    return c.execute(
        text("""SELECT id,try_no,can_write FROM attempt
                    WHERE step_id=:step ORDER BY try_no DESC"""),
        {"step": source.job.task.step},
    ).first()


def _track(c, room, source):
    row = source_state(c, room, source)
    attempt = _attempts(c, source)
    p = source.job.permit
    sections = chapters(
        source.name,
        [(s.start, s.end, "连续矩形卷积", s.widths) for s in source.scenes],
        Control(p.rev, p.rev, True),
    )
    desk.require(all(0 <= s.start < s.end <= source.seconds for s in sections))
    desk.require(all(0 <= a < b <= row.duration_ms for a, b, _ in source.lines))
    chosen = [Span(source.name, "picture", 2515, 2540)] if source.name == "V-01" else []
    view = {
        "id": source.job.task.task,
        "name": source.name,
        "seconds": source.seconds,
        "state": row.status,
        "revision": row.revision,
        "progress": progress.mark(source.job.task.task, row.revision, row.status)["cursor"],
        "attempt": attempt.id if attempt and attempt.can_write else None,
        "tries": attempt.try_no if attempt else 0,
        "gap": sections[0].missing(chosen) if chosen else (),
        "lines": source.lines if row.status == "succeeded" else [],
        "frames": [
            {
                "time": s.start,
                "title": s.title,
                "detail": s.explanation,
                "available": s.start in source.frames,
            }
            for s in source.scenes
        ],
        "chapters": [
            {
                "topic": s.topic,
                "widths": s.widths,
                "start": s.start,
                "end": s.end,
                "cuts": s.cuts,
                "highlight": s.highlight,
            }
            for s in sections
        ],
    }
    return view, sections


def process(c, room, actor, account, subject, action, body):
    source = room.studio.task(subject)
    desk.require(source and source_allowed(c, room, actor, source, account))
    row = source_state(c, room, source)
    desk.require(row.revision == body["expected_revision"])
    observed = _attempts(c, source)
    job = source.job
    if action == "retry":
        desk.require(row.status == "failed" and observed and not observed.can_write and observed.try_no == 1)
        key = course_jobs.start(c, job, source.recovery, row.revision, manual=True)
        desk.require(key)
        return key, row.revision + 1, "running"
    desk.require(
        action == "checks"
        and row.status in ("running", "unknown")
        and observed
        and observed.can_write
        and observed.id == body["attempt"]
    )
    lookup = row.status == "unknown"
    # Isolated provider observations are pinned to the original source and writer. No new attempt on lookup.
    outcome = source.receipts[int(lookup)]
    stamp = desk.fingerprint([source.digest, str(observed.id), outcome, source.lines])
    desk.require(course_jobs.record(c, job, source.recovery, observed.id, outcome, stamp, reconciled=lookup))
    return observed.id, row.revision + 1, outcome


def _current(c, room, recipe, *, lock=False):
    args = {
        "template": recipe.id,
        "plan": room.plan,
        "org": room.org,
        "format": recipe.fmt,
        "aspect": recipe.aspect,
        "version": recipe.revision,
        "digest": desk.fingerprint(recipe.profile()),
    }
    desk.require(
        c.scalar(
            text(
                """SELECT id FROM version_ref WHERE id=:template AND org_id=:org AND
        kind='template' AND revision=:version AND digest=:digest"""
                + (" FOR UPDATE" if lock else "")
            ),
            args,
        )
    )
    return c.execute(
        text("""SELECT r.revision,t.id,t.accepted FROM service_result r
        JOIN trial_check t ON t.id=r.resource_id AND t.template_ref=r.subject_id
        WHERE r.plan_ref=:plan AND r.subject_id=:template AND r.action='studio.trials'
            AND t.aspect=:aspect AND t.format_key=:format
        ORDER BY r.revision DESC LIMIT 1"""),
        args,
    ).one_or_none()


def review(c, room, actor, subject, body):
    recipe = room.studio.recipes.get(subject)
    desk.require(recipe and body["profile"] == desk.fingerprint(recipe.profile()))
    last = _current(c, room, recipe, lock=True)
    seq = last.revision if last else 0
    desk.require(seq == body["expected_revision"] and not (last and last.accepted))
    sample = desk.document(
        c,
        room,
        recipe.id,
        "first_sample",
        seq + 1,
        {**recipe.profile(), "reason": body["reason"], "approved": body["approved"]},
        module="02",
    )
    key, passed = campaign.trial(
        c,
        actor,
        recipe.id,
        sample,
        recipe.fmt,
        recipe.aspect,
        approved=body["approved"],
        regions=recipe.regions,
        viewport=recipe.viewport,
    )
    return key, seq + 1, "approved" if passed else "cropped" if body["approved"] else "declined"


def dependencies(c, room, slot):
    if not room.studio:
        return True
    recording = room.studio.dependencies[slot.work]
    try:
        return all(
            source_state(c, room, room.studio.tracks[k]).status == "succeeded" for k in sorted(recording)
        )
    except Insufficient:
        return False


def gate(c, room, slot):
    if not room.studio:
        return slot.trial
    trial = _current(c, room, room.studio.recipes[slot.trial], lock=True)
    desk.require(trial and trial.accepted and dependencies(c, room, slot))
    return trial.id


def _slot(room):
    return next(s for s in room.slots.values() if s.work == room.studio.external.work)


def external_allowed(c, room, actor):
    job = room.studio.external
    slot = _slot(room)
    return (
        job.product in actor.assigned
        and slot.work in actor.assigned
        and job.scope.purpose == "external_edit"
        and job.scope.org == room.org
        and job.scope.version == slot.scope.version
        and current(c, job.scope) == job.permit
        and desk.visible(c, slot)
        and dependencies(c, room, slot)
    )


def receipt_allowed(c, room, actor, account, subject, action, resource):
    if not room.studio or actor.role != "editor" or subject not in actor.assigned:
        return False
    if action in ("studio.retry", "studio.checks"):
        s = room.studio.task(subject)
        return bool(s and source_allowed(c, room, actor, s, account))
    if action == "studio.sequences":
        return bool(sequence(c, room, actor, resource, account))
    if action == "studio.trials":
        return subject in room.studio.recipes
    return (
        action in ("studio.packages", "studio.returns")
        and subject == room.studio.external.product
        and external_allowed(c, room, actor)
    )


def _package(c, room):
    job = room.studio.external
    return c.execute(
        text("""SELECT m.id,m.revision,v.id AS production_ref,f.digest,d.body,v.digest AS manifest,
                 v.revision AS generation
          FROM media_version m JOIN media_product p ON p.id=m.product_id
          JOIN version_ref v ON v.object_id=p.id AND v.org_id=:org AND v.kind='external_package'
                 AND v.owner_module='02' AND (m.revision=1 OR v.id=m.production_ref)
          JOIN desk_document d ON d.version_id=v.id JOIN asset_version f ON f.id=m.output_ref
          WHERE p.id=:product AND p.work_id=:work ORDER BY m.revision DESC,v.revision DESC LIMIT 1"""),
        {"product": job.product, "work": job.work, "org": room.org},
    ).one_or_none()


def package(c, room, actor, body):
    job = room.studio.external
    slot = _slot(room)
    row = desk.snapshot(c, room, slot, lock=True)
    desk.require(external_allowed(c, room, actor))
    old = _package(c, room)
    if old:
        desk.require(
            old.revision == 1
            and old.manifest == desk.fingerprint(old.body)
            and old.body["version"] < row["revision"]
            and old.body["draft"] != str(row.get("draft"))
        )
    desk.require(
        row["state"] in ("draft", "returned")
        and row["draft"] == body["draft"]
        and row["channel"] == body["channel"]
        and row["revision"] == body["expected_revision"]
        and row["content"]["release"] == job.before
    )
    trial = gate(c, room, slot)
    before = slot.releases[job.before]
    after = slot.releases[job.after]
    desk.require(before.aspect == after.aspect and before.digest != after.digest and after.complete)
    ref = desk.document(
        c,
        room,
        job.product,
        "external_package",
        old.generation + 1 if old else 1,
        {
            "draft": str(row["draft"]),
            "source": str(slot.scope.version),
            "trial": str(trial),
            "before": desk.selection_digest(slot, row["content"]),
            "after": after.digest,
            "editing": [str(job.permit.scope), job.permit.rev],
            "version": row["revision"],
        },
        module="02",
    )
    if old:
        # Same original clip, new editing instructions. Keep the previous manifest for audit.
        desk.require(old.digest == before.digest)
        return ref, old.generation + 1, "packaged"
    key = uuid4()
    args = {
        "product": job.product,
        "work": slot.work,
        "recipe": slot.trial,
        "id": key,
        "aspect": before.aspect,
        "ref": ref,
        "output": before.output,
        "digest": before.digest,
        "proof": actor.proof(c, "local_package", key, before.digest),
    }
    c.execute(text("INSERT INTO media_product VALUES(:product,:work,:recipe)"), args)
    desk.require(
        c.execute(
            text("""INSERT INTO media_version SELECT :id,:product,1,:aspect,:ref,id,:proof
        FROM asset_version WHERE id=:output AND digest=:digest"""),
            args,
        ).rowcount
        == 1
    )
    desk.seal(c, actor, slot, before, media=key)
    return ref, 1, "packaged"


def receive(c, room, actor, body):
    job = room.studio.external
    slot = _slot(room)
    row = desk.snapshot(c, room, slot, lock=True)
    desk.require(external_allowed(c, room, actor))
    last = _package(c, room)
    desk.require(
        last
        and last.production_ref == body["manifest"]
        and body["expected_revision"] == 1
        and last.manifest == desk.fingerprint(last.body)
    )
    after = slot.releases[job.after]
    trial = gate(c, room, slot)
    desk.require(
        last.body["after"] == after.digest
        and last.body["trial"] == str(trial)
        and last.body["editing"] == [str(job.permit.scope), job.permit.rev]
    )
    if after.video is not None:
        desk.require(body["content"])
        try:
            data = b64decode(body["content"], validate=True)
        except (BadBase64, ValueError):
            raise desk.InvalidRecord("invalid media") from None
        desk.require(data == after.video and sha256(data).hexdigest() == after.digest)
    else:
        desk.require(body["content"] is None)
    key, new = campaign.accept_return(
        c,
        replace(actor, role="video_editor"),
        job.product,
        1,
        after.aspect,
        trial,
        last.production_ref,
        after.output,
        after.digest,
        [(job.scope, job.permit)],
    )
    if not new:
        return key, 2, "duplicate"
    desk.require(
        row["state"] in ("draft", "returned")
        and str(row["draft"]) == last.body["draft"]
        and desk.selection_digest(slot, row["content"]) == last.body["before"]
    )
    desk.seal(c, actor, slot, after, media=key)
    desk.save(c, room, actor, slot, row, {"release": job.after})
    return key, 2, "returned_file"


def approved_return(c, room, slot, row, release):
    if not room.studio or room.studio.external.work != slot.work:
        return None
    package = _package(c, room)
    if not package or package.revision != 2 or package.digest != release.digest:
        return None
    desk.require(package.manifest == desk.fingerprint(package.body))
    # Later edits create a fresh media/version association and require the normal review again.
    if row["revision"] != package.body["version"] + 1:
        return None
    return package.id


def read(c, room, actor, account):
    tracks = []
    included = []
    ready = []
    for s in sorted(room.studio.tracks.values(), key=lambda v: v.job.task.task):
        if not source_allowed(c, room, actor, s, account):
            continue
        view, sections = _track(c, room, s)
        tracks.append(view)
        included.extend(sections)
        if view["state"] == "succeeded":
            ready.append(s.name)
    pairs = [
        {
            "left": a.source,
            "right": b.source,
            "start": a.start,
            "other": b.start,
            "match": kind,
            "a": a.highlight,
            "b": b.highlight,
        }
        for a, b, kind in related(sorted(included, key=lambda x: (x.source, x.start)))
        if a.source != b.source
    ]
    recipes = []
    for uid, r in room.studio.recipes.items():
        if uid not in actor.assigned:
            continue
        trial = _current(c, room, r)
        recipes.append(
            {
                **r.profile(),
                "id": uid,
                "version": r.revision,
                "profile": desk.fingerprint(r.profile()),
                "revision": trial.revision if trial else 0,
                "state": "approved" if trial and trial.accepted else "held" if trial else "pending",
            }
        )
    external = None
    if external_allowed(c, room, actor):
        target = _slot(room)
        job = room.studio.external
        after = target.releases[job.after]
        row = desk.snapshot(c, room, target)
        package_info = _package(c, room)
        stale = bool(
            package_info
            and package_info.revision == 1
            and package_info.body.get("draft") != str(row.get("draft"))
        )
        external = {
            "stale": stale,
            "product": job.product,
            "label": job.after,
            "work": job.work,
            "version": row["revision"],
            "channel": row.get("channel"),
            "draft": row.get("draft"),
            "file": bool(after.video),
            "allowed": bool(
                row["state"] in ("draft", "returned")
                and row["content"]["release"] == job.before
                and any(i["id"] == target.trial and i["state"] == "approved" for i in recipes)
            ),
            "manifest": package_info.production_ref if package_info and not stale else None,
            "revision": package_info.revision if package_info and not stale else 0,
            "expected": after.digest,
            "title": after.label,
            "aspect": after.aspect,
            "duration": after.duration_ms,
            "anchors": len(after.locations),
        }
    return {
        "tracks": sorted(tracks, key=lambda s: s["name"]),
        "recipes": recipes,
        "external": external,
        "minutes": sum(t["seconds"] for t in tracks) // 60,
        "extra": sum(t["seconds"] * max(0, t["tries"] - 1) for t in tracks) // 60,
        "mixed": len(ready) == len(room.studio.tracks),
        "ready": sorted(ready),
        "pairs": pairs,
        "sequences": sequences(c, room, actor, account),
    }


def _cuts(c, room, actor, selections, account=None):
    if not selections or room.plan not in actor.assigned:
        return None
    expected = {UUID(str(i["task"])): i["expected_revision"] for i in selections}
    if len(expected) != len(selections):
        return None
    validated = {}
    for key in sorted(expected):
        src = room.studio.task(key)
        if not src or not source_allowed(c, room, actor, src, account):
            return None
        state = source_state(c, room, src)
        if (
            state.status != "succeeded"
            or state.revision != expected[key]
            or not 0 <= src.begin < src.end <= src.seconds
        ):
            return None
        validated[key] = src
    result = []
    at = 0
    for sel in selections:
        key = UUID(str(sel["task"]))
        src = validated[key]
        end = at + src.end - src.begin
        result.append(
            {
                "name": src.name,
                "task": str(key),
                "expected_revision": expected[key],
                "authority": str(src.job.task.grant),
                "permit": str(src.job.permit.scope),
                "permit_rev": src.job.permit.rev,
                "begin": src.begin,
                "end": src.end,
                "timeline": [at, end],
                "original": src.digest,
                "file": sha256(src.clip).hexdigest() if src.clip else None,
            }
        )
        at = end
    return {"cuts": result, "duration": at, "maker": str(actor.person), "plan": str(room.plan)}


def assemble(c, room, actor, account, selections):
    manifest = _cuts(c, room, actor, selections, account)
    desk.require(manifest)
    args = {"plan": room.plan, "org": actor.org, "digest": desk.fingerprint(manifest)}
    desk.require(c.scalar(text("SELECT 1 FROM version_ref WHERE id=:plan AND org_id=:org FOR UPDATE"), args))
    existing = c.execute(
        text("""SELECT id,revision FROM version_ref WHERE org_id=:org AND owner_module='02'
        AND kind='internal_sequence' AND object_id=:plan AND digest=:digest"""),
        args,
    ).one_or_none()
    if existing:
        desk.require(sequence(c, room, actor, existing.id, account))
        return existing.id, existing.revision, "reused"
    rev = c.scalar(
        text("""SELECT coalesce(max(revision),0)+1 FROM version_ref WHERE org_id=:org
        AND object_id=:plan AND owner_module='02' AND kind='internal_sequence'"""),
        args,
    )
    uid = desk.document(c, room, room.plan, "internal_sequence", rev, manifest, module="02")
    return uid, rev, "assembled"


def sequence(c, room, actor, uid, account=None):
    row = c.execute(
        text("""SELECT v.digest,d.body FROM version_ref v JOIN desk_document d ON d.version_id=v.id
           WHERE v.org_id=:org AND v.owner_module='02' AND v.object_id=:plan
             AND v.kind='internal_sequence' AND v.id=:id"""),
        {"org": actor.org, "plan": room.plan, "id": uid},
    ).one_or_none()
    if not row or desk.fingerprint(row.body) != row.digest or row.body.get("maker") != str(actor.person):
        return None
    if _cuts(c, room, actor, row.body["cuts"], account) != row.body:
        return None
    return {
        "id": uid,
        "duration": row.body["duration"],
        "cuts": [
            {
                "name": item["name"],
                "start": item["begin"],
                "end": item["end"],
                "timeline": item["timeline"],
                "playable": bool(item["file"]),
            }
            for item in row.body["cuts"]
        ],
    }


def sequences(c, room, actor, account):
    ids = c.scalars(
        text("""SELECT v.id FROM version_ref v JOIN desk_document d ON d.version_id=v.id
        JOIN service_result r ON r.plan_ref=:plan AND r.resource_id=v.id AND r.action='studio.sequences'
        WHERE v.org_id=:org AND v.owner_module='02' AND v.object_id=:plan AND v.kind='internal_sequence'
        AND d.body->>'maker'=:person GROUP BY v.id,v.revision ORDER BY max(r.recorded_at) DESC,v.revision DESC LIMIT 10"""),
        {"org": actor.org, "plan": room.plan, "person": str(actor.person)},
    ).all()
    return [item for uid in ids if (item := sequence(c, room, actor, uid, account))]
