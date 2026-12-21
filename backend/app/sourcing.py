"""P0 knowledge and whole-file publication decisions, independent of the teaching roster."""

from dataclasses import asdict, dataclass, replace
from uuid import UUID, uuid4

from sqlalchemy import text

from . import desk
from .materials import Permit, Scope, current, decide, recheck_locked


@dataclass(frozen=True)
class Fact:
    topic: str
    statement: str
    condition: str
    counterexample: str
    formula: str


@dataclass(frozen=True)
class Packet:
    """Server-registered, whole asset. A derivative must have a publication basis of its own."""

    title: str
    scope: Scope
    target: Permit
    processing_audience: UUID
    processing: Permit
    digest: str
    public_basis: str | None
    flags: tuple[str, ...]
    fact: Fact
    offset_ms: int = 0
    topic_allowed: bool = True

    def internal(self):
        return replace(self.scope, purpose="processing", audience=self.processing_audience)


def _page(row, version):
    anchor = {"id": str(row.id), "page": row.page_no, "region": str(row.region_ref)}
    if row.region_kind == "region":
        return anchor
    body = row.body
    desk.require(
        isinstance(body, dict)
        and row.digest == desk.fingerprint(body)
        and body.get("version") == str(version)
        and body.get("page") == row.page_no
    )
    if row.region_kind == "lesson":
        # Teaching permits a whole-page reference, never its text under the marketing grant.
        desk.require(row.object_id == version)
        return anchor
    desk.require(
        row.region_kind == "source_region"
        and row.object_id == row.id
        and body.get("part") in ("formula", "figure")
    )
    box = body.get("box")
    desk.require(isinstance(box, list) and len(box) == 4 and all(type(v) is int for v in box))
    x, y, width, height = box
    desk.require(0 <= x < x + width <= 600 and 0 <= y < y + height <= 420)
    return dict(anchor, part=body["part"], box=box)


def packet_body(c, p):
    args = {"scope": p.target.scope, "org": p.scope.org, "v": p.scope.version, "audience": p.scope.audience}
    asset = c.execute(
        text("""SELECT v.digest,v.duration_ms,v.page_count FROM permit_scope s
        JOIN applicability u ON u.id=s.applies_to AND u.org_id=:org
        JOIN asset_version v ON v.id=s.asset_version_id JOIN asset a ON a.id=v.asset_id AND a.org_id=:org
        WHERE s.id=:scope AND s.asset_version_id=:v AND s.applies_to=:audience AND s.purpose='admissions'"""),
        args,
    ).one_or_none()
    desk.require(asset and asset.digest == p.digest and p.scope.purpose == "admissions" and p.offset_ms >= 0)
    locations = []
    for row in c.execute(
        text("""SELECT l.id,l.kind,l.page_no,l.region_ref,l.track_no,l.start_ms,l.end_ms,
            v.kind AS region_kind,v.object_id,v.digest,d.body
            FROM location l LEFT JOIN version_ref v ON v.id=l.region_ref AND v.org_id=:org
            LEFT JOIN desk_document d ON d.version_id=v.id
            WHERE l.asset_version_id=:v ORDER BY l.loc_no"""),
        args,
    ):
        if row.kind == "page":
            desk.require(asset.page_count and row.page_no <= asset.page_count)
            locations.append(_page(row, p.scope.version))
        else:
            desk.require(asset.duration_ms and row.end_ms <= asset.duration_ms)
            locations.append(
                {
                    "id": str(row.id),
                    "track": row.track_no,
                    "span": [row.start_ms, row.end_ms],
                    "original": [p.offset_ms + row.start_ms, p.offset_ms + row.end_ms],
                }
            )
    return {
        "title": p.title,
        "version": str(p.scope.version),
        "file_digest": asset.digest,
        "scope": str(p.target.scope),
        "revision": p.target.rev,
        "processing": [str(p.processing.scope), p.processing.rev],
        "flags": list(p.flags),
        "basis": p.public_basis,
        "fact": asdict(p.fact),
        "locations": locations,
        "topic_allowed": p.topic_allowed,
    }


def votes(c, p):
    return {
        row.lane: row
        for row in c.execute(
            text("""
        SELECT DISTINCT ON (s.lane) s.id,s.lane,s.seq,s.signer,s.accepted,s.reason,
            v.digest,d.body,s.permit_rev,s.recorded_at
        FROM source_vote s JOIN desk_document d ON d.version_id=s.packet_ref
        JOIN version_ref v ON v.id=d.version_id AND v.org_id=:org
        WHERE s.scope_id=:scope AND s.target_rev=:rev AND s.asset_version_id=:version
        ORDER BY s.lane,s.seq DESC"""),
            {"scope": p.target.scope, "rev": p.target.rev, "version": p.scope.version, "org": p.scope.org},
        )
    }


@dataclass(frozen=True)
class Approved:
    """Read-only inputs for the current transaction, never an authorization for another request."""

    body: dict
    binding: str
    signatures: dict[str, str]


def approved(c, p, *, body=None, decisions=None) -> Approved | None:
    if not p.public_basis or p.flags or current(c, p.scope) != p.target:
        return None
    rows = votes(c, p) if decisions is None else decisions
    if set(rows) != {"file", "facts"} or rows["facts"].signer == rows["file"].signer:
        return None
    canonical = packet_body(c, p) if body is None else body
    binding = desk.fingerprint(canonical)
    if not all(v.accepted and v.body == canonical and v.digest == binding for v in rows.values()):
        return None
    if not c.scalar(
        text("SELECT 1 FROM permit_decision WHERE scope_id=:scope AND rev=:rev AND person_id=:signer"),
        {"scope": p.target.scope, "rev": p.target.rev, "signer": rows["file"].signer},
    ):
        return None
    return Approved(canonical, binding, {lane: str(v.id) for lane, v in rows.items()})


def active(c, p, *, body=None, decisions=None):
    return approved(c, p, body=body, decisions=decisions) is not None


def cards(c, room, actor):
    items = []
    for version, p in sorted(room.sources.items(), key=lambda pair: pair[1].target.scope):
        if (
            version not in actor.assigned
            or actor.org != p.scope.org
            or current(c, p.internal()) != p.processing
        ):
            continue
        data = packet_body(c, p)
        rows = votes(c, p)
        card = dict(data, digest=desk.fingerprint(data), active=active(c, p, body=data, decisions=rows))
        for lane in ("file", "facts"):
            row = rows.get(lane)
            card[lane] = (
                {
                    "seq": row.seq,
                    "accepted": row.accepted,
                    "reason": row.reason,
                    "at": row.recorded_at,
                    "own": row.signer == actor.person,
                }
                if row
                else {"seq": 0}
            )
        if actor.role == "teacher":
            card.pop("basis")
        items.append((p, card))
    locked = {p.processing for p, _ in items} | {p.target for p, card in items if card["active"]}
    valid = recheck_locked(c, locked)
    visible = []
    for p, card in items:
        if p.processing in valid:
            card["active"] = card["active"] and p.target in valid
            visible.append(card)
    return sorted(visible, key=lambda item: item["title"])


def vote(c, room, actor, p, lane, body):
    actor.check(c, {"facts": "teacher", "file": "manager"}[lane], p.scope.version)
    desk.require(p.scope.org == room.org and current(c, p.internal()) == p.processing)
    # Both lanes serialize here, including simultaneous submissions by aliases of one person.
    lock = c.execute(
        text("SELECT current_rev FROM permit_scope WHERE id=:id FOR UPDATE"), {"id": p.target.scope}
    ).one()
    data = packet_body(c, p)
    desk.require(desk.fingerprint(data) == body["packet"])
    rows = votes(c, p)
    prev = rows.get(lane)
    seq = (prev.seq if prev else 0) + 1
    desk.require(not (prev and prev.accepted) and body["expected_revision"] == seq - 1)
    other = rows.get("file" if lane == "facts" else "facts")
    existing = bool(other and other.accepted)
    desk.require((lock.current_rev or 0) == p.target.rev - int(not (existing and lane == "facts")))
    accepted = body["accepted"]
    if existing:
        desk.require(other.body == data and other.digest == body["packet"])
        desk.require(not accepted or other.signer != actor.person)
    uid = uuid4()
    revision = None
    if accepted:
        desk.require(data["locations"])
        if lane == "facts":
            desk.require(all(x.strip() for x in data["fact"].values()))
        else:
            desk.require(not p.flags and p.public_basis and p.public_basis.strip())
            reason = actor.proof(c, "permit_reason", p.target.scope, desk.fingerprint([str(uid), body]))
            permit = decide(
                c, p.scope, expected=p.target.rev - 1, allow=True, person=actor.person, reason=reason
            )
            desk.require(permit == p.target)
            revision = permit.rev
    doc = desk.document(
        c,
        room,
        uid,
        "knowledge_check" if lane == "facts" else "release_check",
        1,
        data,
        module="05" if lane == "facts" else "03",
    )
    c.execute(
        text("""INSERT INTO source_vote VALUES(:id,:scope,:asset,:process,:rev,:target,:lane,:seq,
        :person,:accepted,:reason,:doc,:permit,clock_timestamp())"""),
        {
            "id": uid,
            "scope": p.target.scope,
            "asset": p.scope.version,
            "process": p.processing.scope,
            "rev": p.processing.rev,
            "target": p.target.rev,
            "lane": lane,
            "seq": seq,
            "person": actor.person,
            "accepted": accepted,
            "reason": body["reason"],
            "doc": doc,
            "permit": revision,
        },
    )
    desk.require(current(c, p.internal()) == p.processing)
    if accepted and existing:
        desk.require(active(c, p))
        return uid, seq, "cleared"
    return uid, seq, "accepted" if accepted else "returned"


def source_for(c, slot, row, *, checked=None):
    p = slot.packet
    data = checked.body if checked else packet_body(c, p)
    permitted = {str(i) for value in slot.releases.values() for i in value.locations}
    locs = [loc for loc in data["locations"] if loc["id"] in permitted]
    desk.require(permitted and len(locs) == len(permitted))
    selector = {"version": data["version"], "title": p.title, "topic_allowed": p.topic_allowed}
    if row["state"] in ("needs_input", "new"):
        return selector
    signatures = checked.signatures if checked else {lane: str(v.id) for lane, v in votes(c, p).items()}
    return {
        **selector,
        "locations": locs,
        "fact": data["fact"],
        "revision": p.target.rev,
        "signatures": signatures,
    }


def boundary(c, slot, body):
    mode = body.pop("mode")
    source = body.pop("source")
    selected = body.pop("attachments")
    if not slot.packet:
        desk.require(not (mode or source or selected is not None))
        return body
    version = slot.scope.version
    desk.require(source == version and mode and body["action"])
    if mode == "attachments":
        desk.require(selected in ([], [version]))
    else:
        desk.require(selected is None and (mode == "independent" or slot.packet.topic_allowed))
    packet = packet_body(c, slot.packet)
    locations = source_for(c, slot, {"state": "brief"})["locations"]
    location = locations[0]
    required = slot.packet.title + (
        " · 第 " + str(location["page"]) + " 页卷积配图" if "page" in location else " · 授权整理片"
    )
    return evaluate(
        dict(body, mode=mode, source=str(version), required=required, binding=desk.fingerprint(packet)),
        selected,
    )


def evaluate(brief, selected):
    missing = []
    if brief["mode"] == "attachments" and not selected:
        missing.append(brief["required"])
    return dict(brief, missing=missing, sources=[] if missing else [brief["source"]])


def supplement(c, room, slot, row, body):
    desk.require(row["state"] == "needs_input" and row["brief_id"] == body["brief"] and slot.packet)
    desk.require(body["attachments"] in ([], [slot.scope.version]))
    brief = evaluate(dict(row["brief"], manual=body["manual"]), body["attachments"])
    desk.require(brief != row["brief"])
    rev = row["revision"] + 1
    uid = desk.document(c, room, slot.work, "brief", rev, brief)
    desk.require(
        c.execute(
            text("""UPDATE work SET revision=:rev,brief_ref=:id
           WHERE id=:work AND brief_ref=:old AND revision=:prior"""),
            {"rev": rev, "id": uid, "work": slot.work, "old": row["brief_id"], "prior": rev - 1},
        ).rowcount
        == 1
    )
    return uid, rev, "needs_input" if brief["missing"] else "brief"
