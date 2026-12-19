"""Atomic registration of an already evidenced PDF version and its page references."""
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection


@dataclass(frozen=True)
class Page:
    page: int
    region: UUID
    content: UUID


@dataclass(frozen=True)
class Edition:
    org: UUID
    asset: UUID
    version: UUID
    number: int
    file: UUID
    digest: str
    page_count: int
    proof: UUID
    parser: UUID
    pages: tuple[Page, ...]


class ImportConflict(Exception):
    """The batch is inconsistent with evidence or an immutable prior version."""


def register(conn: Connection, edition: Edition) -> bool:
    """One ordered text block per supplied region. True for a new edition, False for replay."""
    if not conn.in_transaction():
        raise RuntimeError("registration requires a transaction")
    if not edition.pages or not edition.digest.strip() or edition.number < 1:
        raise ImportConflict("incomplete version")
    with conn.begin_nested():
        conn.execute(text("SET LOCAL lock_timeout = '3s'"))
        args = dict(asset=edition.asset, org=edition.org, version=edition.version,
                    number=edition.number, proof=edition.proof, file=edition.file,
                    digest=edition.digest, total=edition.page_count, parser=edition.parser)
        if not conn.scalar(text("""
            SELECT a.id FROM p032_v1.asset a
            JOIN p032_v1.evidence e ON e.id=a.source_ref AND e.object_ref=a.id AND e.org_id=a.org_id
            WHERE a.id=:asset AND a.org_id=:org FOR UPDATE OF a
        """), args):
            raise ImportConflict("missing source")
        prior = conn.execute(text("""
            SELECT id,file_ref,digest,page_count,registered_ref,file_kind
            FROM p032_v1.asset_version WHERE asset_id=:asset AND version_no=:number
        """), args).one_or_none()
        if prior:
            existing = conn.execute(text("""
                SELECT l.page_no,l.region_ref,c.content_ref,c.parser_ref
                FROM p032_v1.location l JOIN p032_v1.chunk c ON l.id=c.location_id
                WHERE l.asset_version_id=:version ORDER BY l.loc_no,c.part_no
            """), args).all()
            if tuple(prior) != (edition.version, edition.file, edition.digest, edition.page_count,
                                edition.proof, "pdf") or existing != [
                (p.page, p.region, p.content, edition.parser) for p in edition.pages
            ]:
                raise ImportConflict("version number already denotes other input")
            return False

        latest = conn.scalar(text("""
            SELECT coalesce(max(version_no),0) FROM p032_v1.asset_version WHERE asset_id=:asset
        """), args)
        if edition.number != latest + 1:
            raise ImportConflict("nonconsecutive import")
        if not conn.scalar(text("""
            INSERT INTO p032_v1.asset_version
                (id,asset_id,version_no,file_ref,digest,file_kind,page_count,registered_ref)
            SELECT :version,:asset,:number,:file,:digest,'pdf',:total,e.id
            FROM p032_v1.evidence e JOIN p032_v1.version_ref p ON p.org_id=e.org_id
            WHERE e.id=:proof AND e.object_ref=:version AND e.kind='registration'
              AND e.org_id=:org AND p.id=:parser AND p.kind='parser'
            RETURNING id
        """), args):
            raise ImportConflict("missing registration or parser")
        for pos, page in enumerate(edition.pages, 1):
            if not 1 <= page.page <= edition.page_count:
                raise ImportConflict("page outside file")
            row = dict(args, page=page.page, pos=pos, region=page.region, content=page.content)
            if not conn.scalar(text("""
                WITH location AS (
                    INSERT INTO p032_v1.location
                        (id,asset_version_id,loc_no,kind,page_no,region_ref)
                    SELECT gen_random_uuid(),:version,:pos,'page',:page,r.id
                    FROM p032_v1.version_ref r
                    WHERE r.id=:region AND r.org_id=:org AND r.kind='region'
                    RETURNING id
                )
                INSERT INTO p032_v1.chunk
                SELECT gen_random_uuid(),:version,l.id,:parser,1,c.id
                FROM location l CROSS JOIN p032_v1.version_ref c
                WHERE c.id=:content AND c.org_id=:org AND c.kind='text'
                RETURNING id
            """), row):
                raise ImportConflict("missing region or content")
        return True
