"""One version-scoped cleanup effect. The queue carries only the ID of an already committed duty."""

from uuid import UUID

from sqlalchemy import text

from app import academy
from app.campaign import Operator

KIND = "RetrievalSuspended"


def reference(value):
    if type(value) is not str:
        raise ValueError("invalid duty reference")
    parsed = UUID(value)
    if str(parsed) != value:
        raise ValueError("noncanonical duty reference")
    return parsed


def process(engine, database, duty, *, route, redelivered=False):
    key = reference(duty)
    with engine.begin() as c:
        c.execute(text("SET LOCAL search_path=p032_v1,pg_catalog,pg_temp"))
        c.execute(text("SET LOCAL lock_timeout='3s'"))
        c.execute(text("SET LOCAL statement_timeout='5s'"))
        if (c.scalar(text("SELECT current_database()")) != database or
                c.scalar(text("SELECT current_user")) != "runtime_consumer"):
            raise ValueError("wrong consumer")
        # Lock the durable duty first. Look up the receipt in a fresh statement after the wait.
        row = c.execute(text("""SELECT d.target_ref, e.object_id, e.revision, p.person_id,
                  a.org_id, a.environment_ref, q.path
            FROM duty d JOIN domain_event e USING(source,event_id)
            JOIN transport_lab.outbox q ON q.duty_id=d.id
            JOIN evidence a ON a.id=e.actor_ref
            JOIN permit_decision p ON p.scope_id=e.object_id AND p.rev=e.revision AND NOT p.is_allowed
            JOIN suspension s ON s.scope_id=p.scope_id AND s.rev=p.rev
            JOIN permit_scope x ON x.id=e.object_id AND x.current_rev>=e.revision
            WHERE d.id=:id AND d.source='03' AND d.receiver='04' AND d.kind=:kind
              AND e.event_type=d.kind AND e.schema_version=1 AND d.target_ref=e.data_ref
              AND e.revision=e.seq AND x.purpose='admissions'
              AND d.effect_key=e.object_id::text || '/' || e.revision::text
            FOR UPDATE OF d"""), dict(id=key, kind=KIND)).one_or_none()
        if not row or row.path != route:
            raise ValueError("unapproved duty")
        actor = Operator(row.org_id, row.person_id, "cleaner", frozenset([key]), row.environment_ref, "04")
        previous = c.scalar(text("SELECT receipt_ref FROM duty_receipt WHERE duty_id=:id"), dict(id=key))
        removed = 0
        if previous is None:
            # A later approval is a different grant. Never delete a newer cache or historical evidence.
            removed = c.execute(text("""DELETE FROM transport_lab.lookup_cache
                WHERE scope_id=:scope AND revision=:rev AND target_ref=:target"""),
                dict(scope=row.object_id, rev=row.revision - 1, target=row.target_ref)).rowcount
            if removed != 1:
                raise ValueError("uncertain cleanup effect")
        receipt = academy.acknowledge(c, actor, key, KIND, row.target_ref)
        if previous and receipt != previous:
            raise ValueError("receipt changed")
        c.execute(text("""INSERT INTO transport_lab.consumptions(duty_id,effect,redelivered)
                         VALUES (:id,:effect,:redelivered)"""),
                  dict(id=key, effect=removed, redelivered=bool(redelivered)))
        return removed
