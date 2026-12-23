-- The displayed order is never an authorization key.
CREATE TABLE module (
    slug text PRIMARY KEY,
    ordinal smallint NOT NULL UNIQUE CHECK (ordinal BETWEEN 1 AND 6),
    title text NOT NULL UNIQUE
);
INSERT INTO module (slug, ordinal, title) VALUES
    ('content', 1, '多渠道内容运营工作台'),
    ('admissions', 2, '微信 AI 招生顾问'),
    ('data', 3, '招生与教学数据中心'),
    ('platform', 4, '大模型服务平台'),
    ('assessment', 5, '智能组卷与分步评阅系统'),
    ('tutor', 6, '858《信号与系统》AI 私教');

-- This read-only view is for migration audits only. No old row is an active grant.
CREATE VIEW historical_owner WITH (security_barrier=true) AS
    SELECT id, org_id, kind, object_id, revision, digest, owner_module AS previous_owner,
        CASE owner_module
            WHEN '01' THEN 'content'
            WHEN '02' THEN 'content'
            WHEN '03' THEN 'data'
            WHEN '04' THEN 'platform'
            WHEN '05' THEN 'assessment'
            WHEN '06' THEN 'tutor'
        END AS collection, false AS released
    FROM p032_v1.version_ref;

CREATE TABLE account (
    id text PRIMARY KEY,
    display_name text NOT NULL,
    duty text NOT NULL CHECK (duty IN ('admin','editor','advisor','teacher','student')),
    active boolean NOT NULL DEFAULT true,
    generation integer NOT NULL DEFAULT 1
);
CREATE TABLE login (
    token_digest text PRIMARY KEY,
    account_id text NOT NULL REFERENCES account,
    generation integer NOT NULL,
    expires_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX login_expiry ON login (expires_at);
CREATE TABLE audit (
    seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor text NOT NULL,
    module text NOT NULL REFERENCES module,
    action text NOT NULL,
    entity text NOT NULL,
    trace text NOT NULL,
    detail jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX audit_by_entity ON audit (entity, seq);
CREATE TABLE job (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    module text NOT NULL REFERENCES module,
    actor text NOT NULL REFERENCES account,
    kind text NOT NULL,
    business_key text NOT NULL,
    lane text NOT NULL CHECK (lane IN ('live','batch')),
    input jsonb NOT NULL,
    revision integer NOT NULL DEFAULT 1 CHECK (revision > 0),
    state text NOT NULL DEFAULT 'queued' CHECK (state IN
        ('queued','running','succeeded','failed','blocked','cancelled')),
    attempt integer NOT NULL DEFAULT 0,
    lease uuid,
    lease_until timestamptz,
    result jsonb,
    error text,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (module,actor,kind,business_key),
    CHECK ((state='running') = (lease IS NOT NULL AND lease_until IS NOT NULL))
);
CREATE INDEX job_schedule ON job (lane,created_at) WHERE state IN ('queued','running');
CREATE TABLE job_event (
    seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_id uuid NOT NULL REFERENCES job,
    step text NOT NULL,
    state text NOT NULL,
    at timestamptz NOT NULL DEFAULT clock_timestamp(),
    detail jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX job_stream ON job_event (job_id, seq);
CREATE TABLE call_receipt (
    id uuid PRIMARY KEY,
    module text NOT NULL REFERENCES module,
    actor text NOT NULL REFERENCES account,
    task_ref text NOT NULL,
    operation text NOT NULL,
    model text NOT NULL,
    prompt_version text NOT NULL,
    input_digest text NOT NULL,
    state text NOT NULL CHECK (state IN ('reserved','running','completed','unknown','failed','denied')),
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    duration_ms integer,
    tokens_in integer,
    tokens_out integer,
    cost_micro_yuan bigint,
    provider_ref text,
    failure text,
    output jsonb,
    UNIQUE (module,actor,task_ref,operation,input_digest,model,prompt_version)
);
CREATE INDEX calls_by_project ON call_receipt (module,started_at DESC);
CREATE TABLE checkpoint (
    module text NOT NULL REFERENCES module,
    scope text NOT NULL,
    node text NOT NULL,
    revision integer NOT NULL,
    dependencies text NOT NULL,
    output jsonb NOT NULL,
    at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (module,scope,node,revision,dependencies)
);
