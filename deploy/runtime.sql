-- Only for disposable v1 rehearsal installations, outside the domain migration ledger.
CREATE SCHEMA rehearsal;
CREATE TABLE rehearsal.gate (
    singleton boolean PRIMARY KEY CHECK (singleton),
    release text NOT NULL CHECK (release ~ '^[a-f0-9]{64}$'),
    generation text NOT NULL CHECK (generation ~ '^[a-f0-9]{32}$'),
    descriptor text NOT NULL CHECK (descriptor ~ '^[a-f0-9]{64}$'),
    checkpoint integer NOT NULL CHECK (checkpoint > 0),
    phase text NOT NULL CHECK (phase IN ('locked','core','active'))
);
CREATE TABLE rehearsal.pulse (
    singleton boolean PRIMARY KEY CHECK (singleton),
    seen timestamptz,
    ticks bigint NOT NULL CHECK (ticks>=0)
);
INSERT INTO rehearsal.pulse VALUES(true, NULL, 0);
CREATE TABLE rehearsal.probe (
    task_id uuid PRIMARY KEY REFERENCES p032_v1.task(id),
    recovery_id uuid NOT NULL REFERENCES p032_v1.recovery_batch(id),
    acceptance bytea NOT NULL
);
CREATE FUNCTION rehearsal.locked_gate() RETURNS SETOF rehearsal.gate
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog
AS $$ SELECT * FROM rehearsal.gate FOR SHARE $$;
REVOKE ALL ON FUNCTION rehearsal.locked_gate() FROM PUBLIC;
-- Populated only on a separate restore, by the controller after verifying the source cut-off.
CREATE TABLE rehearsal.clearance (
    generation text PRIMARY KEY CHECK (generation ~ '^[a-f0-9]{32}$'),
    descriptor text NOT NULL CHECK (descriptor ~ '^[a-f0-9]{64}$'),
    gap_digest text NOT NULL CHECK (gap_digest ~ '^[a-f0-9]{64}$'),
    batch_id uuid NOT NULL REFERENCES p032_v1.recovery_batch(id),
    core_checked boolean NOT NULL DEFAULT false
);
