-- Optional, synthetic comparison only. Never run on the default path.
CREATE SCHEMA transport_lab;
CREATE TABLE transport_lab.lookup_cache(
    scope_id uuid NOT NULL, revision bigint NOT NULL, target_ref uuid NOT NULL REFERENCES p032_v1.version_ref(id),
    digest text NOT NULL CHECK (digest ~ '^[0-9a-f]{64}$'),
    PRIMARY KEY (scope_id, revision, target_ref),
    FOREIGN KEY (scope_id,revision) REFERENCES p032_v1.permit_decision(scope_id,rev)
);
CREATE TABLE transport_lab.outbox(
    duty_id uuid PRIMARY KEY REFERENCES p032_v1.duty(id),
    path text NOT NULL CHECK (path IN ('broker','database')),
    recorded_sends integer NOT NULL DEFAULT 0 CHECK(recorded_sends>=0)
);
CREATE TABLE transport_lab.consumptions(
    duty_id uuid NOT NULL REFERENCES transport_lab.outbox(duty_id),
    effect integer NOT NULL CHECK(effect IN (0,1)),
    redelivered boolean NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
REVOKE ALL ON SCHEMA transport_lab FROM PUBLIC;
GRANT USAGE ON SCHEMA p032_v1,transport_lab TO runtime_consumer;
GRANT SELECT ON p032_v1.duty,p032_v1.domain_event,p032_v1.evidence,p032_v1.duty_receipt,
    p032_v1.suspension,p032_v1.permit_decision,p032_v1.permit_scope,
    transport_lab.outbox,transport_lab.lookup_cache TO runtime_consumer;
GRANT UPDATE(id) ON p032_v1.duty TO runtime_consumer;
GRANT INSERT ON p032_v1.evidence,p032_v1.receiver_event,p032_v1.receiver_effect,
    p032_v1.duty_receipt,transport_lab.consumptions TO runtime_consumer;
GRANT DELETE ON transport_lab.lookup_cache TO runtime_consumer;
