CREATE TABLE report_series (
    id uuid PRIMARY KEY,
    org_id uuid NOT NULL,
    metric_key text NOT NULL CHECK (btrim(metric_key) <> ''),
    scope_ref uuid NOT NULL REFERENCES version_ref(id),
    rule_ref uuid NOT NULL REFERENCES version_ref(id),
    source_group text NOT NULL CHECK (btrim(source_group) <> ''),
    UNIQUE (org_id,metric_key,scope_ref,rule_ref,source_group),
    UNIQUE (id,rule_ref,source_group)
);

CREATE TABLE report_snapshot (
    id uuid PRIMARY KEY,
    series_id uuid NOT NULL,
    revision bigint NOT NULL CHECK (revision > 0),
    prev_rev bigint,
    source_group text NOT NULL CHECK (btrim(source_group) <> ''),
    rule_ref uuid NOT NULL REFERENCES version_ref(id),
    business_end timestamptz NOT NULL,
    record_end timestamptz NOT NULL,
    built_at timestamptz NOT NULL,
    result_ref uuid NOT NULL REFERENCES version_ref(id),
    publication_ref uuid NOT NULL UNIQUE REFERENCES evidence(id),
    UNIQUE (series_id, revision),
    FOREIGN KEY (series_id, prev_rev) REFERENCES report_snapshot(series_id, revision),
    CHECK ((revision = 1 AND prev_rev IS NULL) OR
           (revision > 1 AND prev_rev IS NOT NULL AND prev_rev = revision - 1)),
    CHECK (record_end <= built_at)
);

CREATE TABLE snapshot_source (
    snapshot_id uuid NOT NULL REFERENCES report_snapshot(id),
    fact_ref uuid NOT NULL REFERENCES version_ref(id),
    role_key text NOT NULL CHECK (btrim(role_key) <> ''),
    PRIMARY KEY (snapshot_id,fact_ref,role_key)
);

CREATE TABLE snapshot_gap (
    snapshot_id uuid NOT NULL REFERENCES report_snapshot(id),
    gap_key text NOT NULL CHECK (btrim(gap_key) <> ''),
    evidence_ref uuid NOT NULL REFERENCES evidence(id),
    PRIMARY KEY (snapshot_id, gap_key)
);

ALTER TABLE report_snapshot ADD CONSTRAINT fk_series_rule
    FOREIGN KEY (series_id,rule_ref,source_group) REFERENCES report_series(id,rule_ref,source_group);

CREATE TABLE learning_batch (
    request_id uuid PRIMARY KEY,
    series_id uuid NOT NULL REFERENCES report_series(id),
    learner_id uuid NOT NULL REFERENCES person(id),
    class_id uuid NOT NULL REFERENCES scope_object(id),
    skill text NOT NULL CHECK (btrim(skill) <> ''),
    request_digest text NOT NULL,
    snapshot_id uuid UNIQUE REFERENCES report_snapshot(id),
    reason text,
    source_rows jsonb,
    result jsonb,
    recorded_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    CHECK ((snapshot_id IS NULL AND reason IS NOT NULL AND source_rows IS NULL AND result IS NULL)
        OR (snapshot_id IS NOT NULL AND reason IS NULL AND source_rows IS NOT NULL
            AND result IS NOT NULL AND jsonb_typeof(source_rows)='array' AND jsonb_typeof(result)='object'))
);
