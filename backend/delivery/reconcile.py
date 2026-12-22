"""Closed synthetic exercise only. Compare full keyed records, import proven facts, never replay commands."""

from __future__ import annotations

import json
from hashlib import sha256

import psycopg
from psycopg import sql
from sqlalchemy import text

from .stack import ensure


ALLOWED = {
    "audit_record", "delivery", "delivery_confirmation", "delivery_observation", "desk_document",
    "desk_result", "domain_event", "duty", "duty_receipt", "evidence", "exam", "exam_control",
    "exam_member", "grade_item", "grade_sign", "ledger_entry", "operation", "paper_receipt",
    "permit_decision", "permit_scope", "point_decision", "receiver_effect", "receiver_event",
    "rubric_point", "service_result", "suspension", "thread_control", "version_ref", "voucher",
    "voucher_decision", "voucher_report", "budget_check", "logical_action", "model_call",
    "call_input", "budget_hold", "call_event", "task", "allowed_set", "allowed_source",
    "allowed_member", "retrieval", "retrieval_item",
}


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def fingerprint(value):
    return sha256(canonical(value)).hexdigest()


def primary_keys(conn):
    rows = conn.execute(text("""
        SELECT c.relname, array_agg(a.attname::text ORDER BY p.ordinality)
        FROM pg_class c JOIN pg_index i ON i.indrelid=c.oid AND i.indisprimary
        CROSS JOIN LATERAL unnest(i.indkey) WITH ORDINALITY p(col,ordinality)
        JOIN pg_attribute a ON (a.attrelid,a.attnum)=(c.oid,p.col)
        WHERE c.relnamespace='p032_v1'::regnamespace AND c.relkind='r'
        GROUP BY c.relname ORDER BY c.relname"""))
    keys = dict(rows.all())
    count = conn.scalar(text("SELECT count(*) FROM pg_tables WHERE schemaname='p032_v1'"))
    ensure(count == len(keys) and count >= 100, "incomplete schema or unkeyed data")
    return keys


def capture(conn):
    conn.execute(text("SET LOCAL TIME ZONE 'UTC'"))
    db = conn.connection.driver_connection
    records = {}
    for name, keys in primary_keys(conn).items():
        rows = {}
        for (raw,) in db.execute(sql.SQL("SELECT to_jsonb(t)::text FROM {} t").format(
                sql.Identifier("p032_v1", name))):
            row = json.loads(raw)
            key = canonical([row[col] for col in keys]).decode()
            ensure(key not in rows, "non-unique state")
            rows[key] = row
        records[name] = rows
    return records


def snapshot(stack):
    with stack.engine.begin() as conn:
        stack.verify_owner(conn)
        ensure(conn.scalar(text("SELECT phase FROM rehearsal.gate FOR UPDATE")) == "locked",
               "writes must be closed")
        return capture(conn)


def summary(state):
    return {"tables": len(state), "populated": sum(bool(rows) for rows in state.values()),
            "rows": sum(map(len, state.values())), "sha256": fingerprint(state)}


def changes(before, after):
    ensure(before.keys() == after.keys(), "schema mismatch")
    result = []
    for name in sorted(before):
        old, new = before[name], after[name]
        ensure(old.keys() <= new.keys(), "a missing fact needs manual investigation")
        for key, row in sorted(new.items()):
            if row != old.get(key):
                result.append(dict(table=name, key=key, before=old.get(key), after=row))
    return result


def evidence(before, after, pair_digest):
    return dict(pair=pair_digest, base=fingerprint(before), target=fingerprint(after),
                items=changes(before, after))


def _apply(db, row, keys):
    # No identifiers from an external dump, HTTP request or callback are used.
    table = sql.Identifier("p032_v1", row["table"])
    args = [canonical(row["after"]).decode()]
    if row["before"] is None:
        stmt = sql.SQL("INSERT INTO {t} SELECT * FROM jsonb_populate_record(NULL::{t}, %s::jsonb)").format(t=table)
    else:
        columns = [n for n in row["after"] if n not in keys and row["after"][n] != row["before"][n]]
        ensure(columns and all(row["before"][k] == row["after"][k] for k in keys), "changed primary key")
        assignments = sql.SQL(",").join(sql.SQL("{c}=x.{c}").format(c=sql.Identifier(n)) for n in columns)
        stmt = sql.SQL("UPDATE {t} t SET {cols} FROM jsonb_populate_record(NULL::{t}, %s::jsonb) x "
                       "WHERE to_jsonb(t)=%s::jsonb").format(t=table, cols=assignments)
        args.append(canonical(row["before"]).decode())
    ensure(db.execute(stmt, args).rowcount == 1, "gap row conflict")


def reconcile(stack, pair, raw, trusted_digest):
    """Apply only this run's independently sealed synthetic differences to the isolated recovery copy."""
    ensure(stack.purpose == "restore" and sha256(raw).hexdigest() == trusted_digest, "unverified gap")
    proof = json.loads(raw)
    ensure(canonical(proof) == raw and proof["pair"] == pair.digest and proof["items"], "wrong gap evidence")
    with stack.engine.begin() as conn:
        stack.verify_owner(conn)
        phase, generation = conn.execute(text("SELECT phase,generation FROM rehearsal.gate FOR UPDATE")).one()
        ensure(phase == "locked" and generation == stack.generation, "wrong recovery generation")
        state = capture(conn)
        ensure(proof["base"] == pair.contents["state"]["sha256"], "wrong recovery point")
        if fingerprint(state) == proof["target"]:
            return "already_reconciled"
        ensure(fingerprint(state) == proof["base"], "different initial state")
        keys = primary_keys(conn)
        pending = proof["items"]
        for row in pending:
            name = row["table"]
            ensure(name in keys and name in ALLOWED, "unexpected gap table")
            if row["before"] is not None:
                old, new = row["before"], row["after"]
                ensure((name == "permit_scope" and new == dict(old, current_rev=old["current_rev"] + 1)) or
                       (name == "task" and old["status"] == "running" and
                        new == dict(old, status="unknown", revision=old["revision"] + 1)), "unexpected update")
            ensure(row["before"] == state[name].get(row["key"]), "before image missing")
            ensure(row["key"] == canonical([row["after"][col] for col in keys[name]]).decode(),
                   "wrong business identity")
        # Non-deferrable foreign keys stay enabled. Retry only local inserts awaiting a parent, never a service.
        db = conn.connection.driver_connection
        while pending:
            deferred = []
            for row in pending:
                try:
                    with db.transaction():
                        _apply(db, row, keys[row["table"]])
                except psycopg.errors.ForeignKeyViolation:
                    deferred.append(row)
            ensure(len(deferred) < len(pending), "incomplete dependency evidence")
            pending = deferred
        ensure(fingerprint(capture(conn)) == proof["target"], "gap reconciliation incomplete")
    return "reconciled"
