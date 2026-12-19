"""Transactional publication of immutable first.v1 reports from complete synthetic exports."""
import json
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from .learning import InvalidBatch, calculate


class PublicationConflict(Exception):
    pass


@dataclass(frozen=True)
class Series:
    id: UUID
    org: UUID
    learner: UUID
    course: UUID
    environment: UUID
    skill: str
    end: datetime

    @property
    def scope_digest(self):
        return digest([str(self.learner), str(self.course), self.skill, self.end.isoformat()])


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return sha256(encode(value).encode()).hexdigest()


def publish(engine, series: Series, request: UUID, rows: list, *, expected_rows: int,
            expected_rev: int, record_end: datetime):
    """Each request is immutable. A rejected export cannot become a published revision."""
    if record_end.utcoffset() is None or series.end.utcoffset() is None:
        raise PublicationConflict("timezone required")
    body = encode(rows)
    args = dict(id=series.id, org=series.org, person=series.learner, course=series.course,
                skill=series.skill, scope=series.scope_digest, end=series.end, cutoff=record_end,
                environment=series.environment,
                request=request, fingerprint=digest([series.scope_digest, record_end.isoformat(),
                                                    expected_rows, expected_rev, body]))
    invalid = None
    try:
        if type(expected_rows) is not int or not isinstance(rows, list) or len(rows) != expected_rows:
            raise InvalidBatch("row_count")
        result = calculate(json.loads(body), series.learner, series.skill, series.end, record_end)
    except InvalidBatch as exc:
        invalid, result = str(exc), None
    # A concurrent publication can win the same revision after this transaction's snapshot.
    for attempt in range(3):
        try:
            with engine.connect().execution_options(isolation_level="REPEATABLE READ") as conn:
                with conn.begin():
                    return _commit(conn, args, expected_rev, body, result, invalid)
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) not in ("40001", "23505") or attempt == 2:
                raise


def _commit(conn, args, expected, body, result, invalid):
    conn.execute(text("SET LOCAL lock_timeout='3s'"))
    conn.execute(text("SET LOCAL search_path=p032_v1,pg_catalog,pg_temp"))
    row = conn.execute(text("""
        SELECT s.rule_ref,r.source_group FROM report_series s
        JOIN version_ref v ON v.id=s.scope_ref AND v.org_id=s.org_id
        JOIN version_ref r ON r.id=s.rule_ref AND r.org_id=s.org_id
        JOIN person p ON p.id=:person AND p.org_id=s.org_id
        JOIN scope_object o ON o.id=:course AND o.org_id=s.org_id AND o.kind='class'
        WHERE s.id=:id AND s.org_id=:org AND s.metric_key='first.v1' AND s.source_group='K'
          AND v.digest=:scope AND r.kind='first.v1' AND v.source_group=r.source_group
        FOR UPDATE OF s
    """), args).one_or_none()
    if not row:
        raise PublicationConflict("series mismatch")
    prior = conn.execute(text("""
        SELECT series_id,request_digest,snapshot_id,reason FROM learning_batch WHERE request_id=:request
    """), args).one_or_none()
    if prior:
        if (prior.series_id, prior.request_digest) != (args["id"], args["fingerprint"]):
            raise PublicationConflict("request reused with different input")
        return prior.snapshot_id, prior.reason
    last = conn.execute(text("""
        SELECT revision,record_end FROM report_snapshot WHERE series_id=:id ORDER BY revision DESC LIMIT 1
    """), args).one_or_none()
    if (last.revision if last else 0) != expected:
        raise PublicationConflict("obsolete base revision")
    if args["cutoff"] < args["end"] or (last and args["cutoff"] < last.record_end):
        raise PublicationConflict("invalid cutoff")
    if invalid:
        conn.execute(text("""
            INSERT INTO learning_batch
              (request_id,series_id,learner_id,class_id,skill,request_digest,reason)
            VALUES (:request,:id,:person,:course,:skill,:fingerprint,:invalid)
        """), dict(args, invalid=invalid))
        return None, invalid

    params = dict(args, rev=expected+1, prev=expected or None, rule=row.rule_ref,
                  group_id=row.source_group, snap=uuid4(), publication=uuid4(), fact=uuid4(),
                  output=uuid4(), body=body, result=encode(result),
                  source_digest=sha256(body.encode()).hexdigest(), result_digest=digest(result))
    conn.execute(text("""
        INSERT INTO version_ref
            (id,org_id,owner_module,kind,object_id,revision,source_group,content_ref,digest,recorded_at)
        VALUES (:fact,:org,'05','learning_export',:id,:rev,:group_id,:request,:source_digest,now()),
               (:output,:org,'03','learning_result',:id,:rev,:group_id,:request,:result_digest,now())
    """), params)
    conn.execute(text("""
        INSERT INTO evidence (id,org_id,environment_ref,issuer,kind,object_ref,digest,recorded_at)
        SELECT :publication,:org,id,'03','report_publication',:snap,:fingerprint,now()
        FROM version_ref WHERE org_id=:org AND kind='environment' AND id=:environment
    """), params)
    conn.execute(text("""
        INSERT INTO report_snapshot
            (id,series_id,revision,prev_rev,source_group,rule_ref,business_end,record_end,
             built_at,result_ref,publication_ref)
        VALUES (:snap,:id,:rev,:prev,'K',:rule,:end,:cutoff,statement_timestamp(),:output,:publication)
    """), params)
    conn.execute(text("INSERT INTO snapshot_source VALUES (:snap,:fact,'first.v1')"), params)
    conn.execute(text("""
        INSERT INTO learning_batch
          (request_id,series_id,learner_id,class_id,skill,request_digest,snapshot_id,source_rows,result)
        VALUES (:request,:id,:person,:course,:skill,:fingerprint,:snap,
                CAST(:body AS jsonb),CAST(:result AS jsonb))
    """), params)
    return params["snap"], None


def report(conn, series: Series, revision=None):
    """Call only after verifying live identity, membership and purpose."""
    row = conn.execute(text("""
        SELECT s.id,s.revision,s.business_end,b.result,r.digest
        FROM p032_v1.report_snapshot s
        JOIN p032_v1.report_series t ON s.series_id=t.id
        JOIN p032_v1.version_ref v ON v.id=t.scope_ref AND v.org_id=t.org_id
        JOIN p032_v1.learning_batch b ON b.snapshot_id=s.id AND b.series_id=t.id
        JOIN p032_v1.version_ref r ON r.id=s.result_ref AND r.org_id=t.org_id
        WHERE t.id=:id AND t.org_id=:org AND t.metric_key='first.v1' AND t.source_group='K'
          AND b.learner_id=:person AND b.class_id=:course AND b.skill=:skill
          AND v.digest=:scope AND s.revision=coalesce(CAST(:rev AS bigint),s.revision)
        ORDER BY s.revision DESC LIMIT 1
    """), dict(id=series.id, org=series.org, person=series.learner, course=series.course,
               skill=series.skill, scope=series.scope_digest, rev=revision)).one_or_none()
    if not row:
        return None
    if digest(row.result) != row.digest:
        raise PublicationConflict("report integrity failure")
    return dict(snapshot=str(row.id), revision=row.revision, rule="first.v1",
                as_of=series.end.isoformat(), **row.result)
