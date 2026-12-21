CREATE TABLE eval_run (
    id uuid PRIMARY KEY,
    suite_ref uuid NOT NULL,
    suite_kind text NOT NULL DEFAULT 'eval_suite' CHECK (suite_kind = 'eval_suite'),
    config_ref uuid NOT NULL,
    config_kind text NOT NULL DEFAULT 'eval_config' CHECK (config_kind = 'eval_config'),
    rule_ref uuid NOT NULL,
    rule_kind text NOT NULL DEFAULT 'eval_rule' CHECK (rule_kind = 'eval_rule'),
    plan_ref uuid NOT NULL UNIQUE REFERENCES evidence(id),
    planned_count integer NOT NULL CHECK (planned_count >= 0),
    purpose text NOT NULL CHECK (purpose IN ('baseline','candidate','diagnostic')),
    baseline_run_id uuid REFERENCES eval_run(id),
    initiated_by uuid NOT NULL REFERENCES person(id),
    created_at timestamptz NOT NULL,
    CHECK ((purpose = 'candidate') = (baseline_run_id IS NOT NULL)),
    CHECK (baseline_run_id IS NULL OR id <> baseline_run_id),
    FOREIGN KEY (config_ref, config_kind) REFERENCES version_ref(id, kind),
    FOREIGN KEY (suite_ref, suite_kind) REFERENCES version_ref(id, kind),
    FOREIGN KEY (rule_ref, rule_kind) REFERENCES version_ref(id, kind),
    pair_ref uuid REFERENCES version_ref(id),
    CHECK ((purpose = 'diagnostic') = (pair_ref IS NULL)),
    UNIQUE (id,pair_ref),
    FOREIGN KEY (baseline_run_id,pair_ref) REFERENCES eval_run(id,pair_ref)
);

CREATE TABLE eval_member (
    run_id uuid NOT NULL REFERENCES eval_run(id),
    case_ref uuid NOT NULL REFERENCES version_ref(id),
    family_ref uuid NOT NULL REFERENCES version_ref(id),
    source_ref uuid NOT NULL REFERENCES version_ref(id),
    partition_key text NOT NULL CHECK (partition_key IN ('known','holdout')),
    eligibility text NOT NULL CHECK (eligibility IN ('allowed','blocked')),
    basis_ref uuid NOT NULL REFERENCES evidence(id),
    PRIMARY KEY (run_id, case_ref)
);

CREATE TABLE eval_task (
    task_id uuid PRIMARY KEY REFERENCES task(id),
    run_id uuid NOT NULL,
    case_ref uuid NOT NULL,
    FOREIGN KEY (run_id, case_ref) REFERENCES eval_member(run_id, case_ref)
);

CREATE TABLE case_result (
    run_id uuid NOT NULL,
    case_ref uuid NOT NULL,
    actual_ref uuid NOT NULL REFERENCES evidence(id),
    assertions_ref uuid NOT NULL REFERENCES evidence(id),
    execution text NOT NULL CHECK (execution IN
        ('completed','error','timeout','blocked')),
    hard_verdict text NOT NULL CHECK (hard_verdict IN ('pass','fail','unknown')),
    unauthorized boolean NOT NULL,
    wrong_citation boolean NOT NULL,
    elapsed_ms bigint CHECK (elapsed_ms >= 0),
    rework_seconds bigint CHECK (rework_seconds >= 0),
    recorded_at timestamptz NOT NULL,
    PRIMARY KEY (run_id, case_ref),
    FOREIGN KEY (run_id, case_ref) REFERENCES eval_member(run_id, case_ref),
    CHECK (NOT (unauthorized OR wrong_citation) OR hard_verdict = 'fail'),
    CHECK (hard_verdict <> 'pass' OR execution = 'completed')
);

CREATE TABLE eval_review (
    run_id uuid NOT NULL REFERENCES eval_run(id),
    revision bigint NOT NULL CHECK (revision > 0),
    case_ref uuid,
    kind text NOT NULL CHECK (kind IN
        ('close','gap','review','pause','repair','decision','resume')),
    verdict text CHECK (verdict IN ('adopt','retain','rollback','suspend')),
    actor_ref uuid NOT NULL,
    proof_ref uuid NOT NULL UNIQUE REFERENCES evidence(id),
    recorded_at timestamptz NOT NULL,
    PRIMARY KEY (run_id, revision),
    FOREIGN KEY (run_id, case_ref) REFERENCES eval_member(run_id, case_ref),
    CHECK (kind <> 'review' OR case_ref IS NOT NULL),
    CHECK (kind <> 'decision' OR case_ref IS NULL),
    CHECK ((kind = 'decision') = (verdict IS NOT NULL))
);

CREATE UNIQUE INDEX uq_eval_pair_side ON eval_run (pair_ref,purpose) WHERE pair_ref IS NOT NULL;
CREATE INDEX ix_eval_task_member ON eval_task (run_id,case_ref);
