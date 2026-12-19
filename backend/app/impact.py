"""Append-only adoption records and internal withdrawal handling."""
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text

from .materials import Permit, Scope, current


class InvalidRecord(Exception):
    pass


@dataclass(frozen=True)
class Adoption:
    id: UUID
    slot: str
    pos: int
    scope: Scope
    permit: Permit
    location: UUID
    proof: UUID
    parent: UUID | None = None
    mapping: UUID | None = None


def evidence(conn, org, proof, subject, kind):
    if not conn.scalar(text("""
        SELECT 1 FROM p032_v1.evidence
        WHERE org_id=:org AND id=:proof AND object_ref=:subject AND kind=:kind
    """), dict(org=org, proof=proof, subject=subject, kind=kind)):
        raise InvalidRecord("missing or mismatched evidence")


def seal_draft(conn, *, org, purpose, audience, draft, target, manifest, checked, expected_count,
               uses: tuple[Adoption, ...]):
    """Caller supplies an approved, complete manifest. No mutation of an existing target."""
    if not conn.in_transaction() or not uses:
        raise InvalidRecord("requires a transaction and a nonempty manifest")
    if len(uses) != expected_count or len({item.id for item in uses}) != expected_count:
        raise InvalidRecord("incomplete manifest")
    positions = {}
    for item in uses:
        positions.setdefault(item.slot, []).append(item.pos)
    if any(sorted(seq) != list(range(1, len(seq) + 1)) for seq in positions.values()):
        raise InvalidRecord("invalid source sequence")
    with conn.begin_nested():
        evidence(conn, org, manifest, target, "use_manifest")
        evidence(conn, org, checked, target, "use_check")
        if not conn.scalar(text("""
            SELECT 1 FROM p032_v1.draft_version d
            JOIN p032_v1.version_ref b ON b.id=d.body_ref
            WHERE d.id=:draft AND b.org_id=:org
        """), dict(draft=draft, org=org)):
            raise InvalidRecord("wrong draft")
        # Take all scope locks in stable order before checking any final deadline.
        ordered = sorted(uses, key=lambda u: u.permit.scope)
        for item in ordered:
            if (item.scope.org != org or item.scope.purpose != purpose
                    or item.scope.audience != audience or current(conn, item.scope) != item.permit):
                raise InvalidRecord("inactive permission")
        conn.execute(text("""
            INSERT INTO p032_v1.use_target (id,draft_version_id,manifest_ref,expected_count)
            VALUES (:target,:draft,:manifest,:count)
        """), dict(target=target, draft=draft, manifest=manifest, count=expected_count))
        for item in ordered:
            evidence(conn, org, item.proof, item.id, "actual_use")
            values = dict(id=item.id, target=target, slot=item.slot, pos=item.pos,
                          version=item.scope.version, location=item.location,
                          scope=item.permit.scope, rev=item.permit.rev, proof=item.proof,
                          parent=item.parent, mapping=item.mapping)
            conn.execute(text("""
                INSERT INTO p032_v1.actual_use
                (id,target_id,slot_key,pos,asset_version_id,location_id,scope_id,rev,basis_ref)
                VALUES (:id,:target,:slot,:pos,:version,:location,:scope,:rev,:proof)
            """), values)
            if item.parent is None and item.mapping is None:
                continue
            evidence(conn, org, item.mapping, item.id, "use_mapping")
            if not conn.scalar(text("""
                INSERT INTO p032_v1.use_parent
                    (child_use_id,parent_use_id,scope_id,location_id,mapping_ref)
                SELECT :id,u.id,:scope,:location,:mapping
                FROM p032_v1.actual_use u JOIN p032_v1.use_target t ON t.id=u.target_id
                WHERE u.id=:parent AND t.checked_ref IS NOT NULL AND t.id<>:target
                  AND u.scope_id=:scope AND u.location_id=:location AND u.rev=:rev
                RETURNING child_use_id
            """), values):
                raise InvalidRecord("unverified or unrelated parent")
        for item in ordered:
            if current(conn, item.scope) != item.permit:
                raise InvalidRecord("expired during assembly")
        conn.execute(text("UPDATE p032_v1.use_target SET checked_ref=:proof WHERE id=:id"),
                     dict(proof=checked, id=target))


def affected(conn, org: UUID, suspension: UUID):
    """Return immutable evidence IDs, retaining uses even without a delivery."""
    if not conn.scalar(text("""
        SELECT 1 FROM p032_v1.suspension s
        JOIN p032_v1.permit_scope p ON p.id=s.scope_id
        JOIN p032_v1.asset_version v ON v.id=p.asset_version_id
        JOIN p032_v1.asset a ON a.id=v.asset_id
        JOIN p032_v1.applicability u ON u.id=p.applies_to
        JOIN p032_v1.permit_decision d ON (d.scope_id,d.rev)=(s.scope_id,s.rev)
        JOIN p032_v1.evidence e ON e.id=s.scan_ref
        WHERE s.id=:id AND NOT d.is_allowed AND a.org_id=:org AND u.org_id=:org
          AND e.org_id=:org AND e.object_ref=s.scope_id AND e.kind='suspension_scan'
    """), dict(org=org, id=suspension)):
        raise InvalidRecord("unknown suspension")
    rows = conn.execute(text("""
        SELECT DISTINCT u.target_id, u.id AS use_id, d.id AS delivery_id,
            CASE WHEN d.id IS NULL THEN NULL
                 WHEN w.receipt_ref IS NOT NULL THEN 'withdrawn'
                 WHEN w.request_ref IS NOT NULL THEN 'requested'
                 ELSE 'review' END AS status
        FROM p032_v1.suspension s
        JOIN p032_v1.actual_use u ON u.scope_id=s.scope_id AND u.rev<s.rev
        JOIN p032_v1.use_target t ON t.id=u.target_id
        JOIN p032_v1.evidence b ON b.id=u.basis_ref AND b.org_id=:org
        JOIN p032_v1.evidence m ON m.id=t.manifest_ref AND m.org_id=:org
        LEFT JOIN p032_v1.submission_item i ON i.use_id=u.id
        LEFT JOIN p032_v1.delivery d ON d.submission_id=i.submission_id
          AND d.non_delivery_ref IS NULL AND EXISTS (
              SELECT 1 FROM p032_v1.evidence ev WHERE ev.id=d.snapshot_ref AND ev.org_id=:org
          )
        LEFT JOIN p032_v1.withdrawal w ON w.delivery_id=d.id
        WHERE s.id=:id
        ORDER BY u.target_id,u.id,d.id
    """), dict(org=org, id=suspension)).mappings().all()
    return dict(uses=sorted({r.use_id for r in rows}), targets=sorted({r.target_id for r in rows}),
                deliveries={r.delivery_id: r.status for r in rows if r.delivery_id})


def request_withdrawal(conn, org, suspension, delivery, proof):
    """Several suspensions may converge on the same external delivery."""
    evidence(conn, org, proof, delivery, "withdraw_request")
    if delivery not in affected(conn, org, suspension)["deliveries"]:
        raise InvalidRecord("unrelated delivery")
    return conn.scalar(text("""
        INSERT INTO p032_v1.withdrawal (delivery_id,request_ref) VALUES (:id,:proof)
        ON CONFLICT (delivery_id) DO NOTHING RETURNING delivery_id
    """), dict(id=delivery, proof=proof)) is not None


def record_receipt(conn, org, delivery, receipt):
    evidence(conn, org, receipt, delivery, "withdraw_receipt")
    if not conn.scalar(text("""
        UPDATE p032_v1.withdrawal w SET receipt_ref=:receipt
        FROM p032_v1.evidence e WHERE w.delivery_id=:id AND w.request_ref=e.id
          AND e.org_id=:org AND (w.receipt_ref IS NULL OR w.receipt_ref=:receipt)
        RETURNING w.delivery_id
    """), dict(receipt=receipt, id=delivery, org=org)):
        raise InvalidRecord("missing request or conflicting receipt")
