CREATE TABLE version_ref (
    id uuid PRIMARY KEY,
    org_id uuid NOT NULL,
    owner_module text NOT NULL CHECK (btrim(owner_module) <> ''),
    kind text NOT NULL CHECK (btrim(kind) <> ''),
    object_id uuid NOT NULL,
    revision bigint NOT NULL CHECK (revision > 0),
    source_group uuid NOT NULL,
    content_ref uuid NOT NULL,
    digest text NOT NULL CHECK (btrim(digest) <> ''),
    recorded_at timestamptz NOT NULL,
    UNIQUE (org_id, owner_module, kind, object_id, revision),
    UNIQUE (id, kind)
);

CREATE TABLE person (
    id uuid PRIMARY KEY,
    org_id uuid NOT NULL,
    identity_ref uuid NOT NULL UNIQUE,
    UNIQUE (org_id, id)
);

CREATE TABLE scope_object (
    id uuid PRIMARY KEY,
    org_id uuid NOT NULL,
    kind text NOT NULL CHECK (btrim(kind) <> ''),
    stable_key text NOT NULL CHECK (btrim(stable_key) <> ''),
    UNIQUE (org_id,
    kind,
    stable_key),
    UNIQUE (id,
    org_id)
);

CREATE TABLE evidence (
    id uuid PRIMARY KEY,
    org_id uuid NOT NULL,
    environment_ref uuid NOT NULL REFERENCES version_ref(id),
    issuer text NOT NULL CHECK (btrim(issuer) <> ''),
    kind text NOT NULL CHECK (btrim(kind) <> ''),
    object_ref uuid NOT NULL,
    digest text NOT NULL CHECK (btrim(digest) <> ''),
    occurred_at timestamptz,
    recorded_at timestamptz NOT NULL
);

CREATE TABLE account (
    id uuid PRIMARY KEY,
    org_id uuid NOT NULL,
    person_id uuid NOT NULL,
    session_epoch bigint NOT NULL CHECK (session_epoch > 0),
    FOREIGN KEY (org_id, person_id) REFERENCES person(org_id, id),
    UNIQUE (id, person_id)
);

CREATE TABLE web_session (
    id uuid PRIMARY KEY,
    account_id uuid NOT NULL REFERENCES account(id),
    token_digest text NOT NULL UNIQUE CHECK (btrim(token_digest) <> ''),
    session_epoch bigint NOT NULL CHECK (session_epoch > 0),
    created_at timestamptz NOT NULL,
    idle_until timestamptz NOT NULL,
    absolute_until timestamptz NOT NULL,
    revoked_at timestamptz,
    CHECK (created_at < idle_until AND idle_until <= absolute_until),
    CHECK (revoked_at IS NULL OR revoked_at >= created_at)
);

CREATE TABLE identity_scope (
    id uuid PRIMARY KEY,
    kind text NOT NULL CHECK (kind IN ('account','role','member')),
    person_id uuid NOT NULL REFERENCES person(id),
    account_id uuid,
    scope_key uuid NOT NULL,
    current_rev bigint CHECK (current_rev > 0),
    FOREIGN KEY (account_id, person_id) REFERENCES account(id, person_id),
    CHECK ((kind = 'member') = (account_id IS NULL)),
    CHECK (kind <> 'account' OR scope_key = account_id),
    UNIQUE (id, person_id, kind),
    UNIQUE (id, account_id)
);

CREATE TABLE identity_decision (
    scope_id uuid NOT NULL REFERENCES identity_scope(id),
    rev bigint NOT NULL CHECK (rev > 0),
    prev_rev bigint,
    allowed boolean NOT NULL,
    valid_from timestamptz NOT NULL,
    valid_until timestamptz,
    actor_id uuid NOT NULL REFERENCES person(id),
    basis_ref uuid NOT NULL REFERENCES evidence(id),
    recorded_at timestamptz NOT NULL,
    PRIMARY KEY (scope_id, rev),
    FOREIGN KEY (scope_id, prev_rev) REFERENCES identity_decision(scope_id, rev),
    CHECK ((rev = 1 AND prev_rev IS NULL) OR
           (rev > 1 AND prev_rev IS NOT NULL AND prev_rev = rev - 1)),
    CHECK (valid_until IS NULL OR valid_from < valid_until)
);

CREATE TABLE operation (
    id uuid PRIMARY KEY,
    org_id uuid NOT NULL,
    person_id uuid NOT NULL REFERENCES person(id),
    key_digest text NOT NULL CHECK (btrim(key_digest) <> ''),
    request_digest text NOT NULL CHECK (btrim(request_digest) <> ''),
    receipt_ref uuid NOT NULL REFERENCES evidence(id),
    UNIQUE (org_id, person_id, key_digest)
);

CREATE TABLE audit_record (
    id uuid PRIMARY KEY,
    actor_id uuid REFERENCES person(id),
    action_key text NOT NULL CHECK (btrim(action_key) <> ''),
    subject_ref uuid NOT NULL,
    proof_ref uuid NOT NULL REFERENCES evidence(id),
    recorded_at timestamptz NOT NULL
);

CREATE TABLE recovery_batch (
    id uuid PRIMARY KEY,
    environment_ref uuid NOT NULL,
    proof_ref uuid NOT NULL REFERENCES evidence(id),
    started_at timestamptz NOT NULL
);

CREATE TABLE input_version (
    id uuid PRIMARY KEY,
    owner_ref uuid NOT NULL,
    version_no bigint NOT NULL CHECK (version_no > 0),
    inventory_ref uuid NOT NULL REFERENCES version_ref(id),
    UNIQUE (owner_ref, version_no)
);

CREATE TABLE task_grant (
    id uuid PRIMARY KEY,
    input_id uuid NOT NULL REFERENCES input_version(id),
    account_id uuid NOT NULL,
    person_id uuid NOT NULL,
    action_key text NOT NULL, purpose text NOT NULL,
    ceiling_ref uuid NOT NULL REFERENCES version_ref(id),
    issued_ref uuid NOT NULL REFERENCES evidence(id),
    FOREIGN KEY (account_id, person_id) REFERENCES account(id, person_id),
    UNIQUE (id, input_id),
    CONSTRAINT uq_grant_actor
    UNIQUE (id, account_id, person_id)
);

CREATE TABLE task (
    id uuid PRIMARY KEY,
    owner_module text NOT NULL,
    input_id uuid NOT NULL,
    grant_id uuid NOT NULL UNIQUE,
    predecessor_id uuid UNIQUE REFERENCES task(id),
    status text NOT NULL CHECK (status IN
        ('queued','running','waiting_child','needs_input','pausing','paused',
         'unknown','failed','handoff','succeeded','superseded','invalid')),
    revision bigint NOT NULL CHECK (revision > 0),
    ready_at timestamptz,
    FOREIGN KEY (grant_id, input_id) REFERENCES task_grant(id, input_id),
    CHECK (predecessor_id IS NULL OR predecessor_id <> id),
    CHECK (status <> 'queued' OR ready_at IS NOT NULL),
    UNIQUE (id, input_id)
);

CREATE TABLE task_step (
    id uuid PRIMARY KEY,
    task_id uuid NOT NULL REFERENCES task(id),
    step_key text NOT NULL CHECK (btrim(step_key) <> ''),
    CONSTRAINT uq_step_position UNIQUE (task_id, step_key),
    CONSTRAINT uq_step_task UNIQUE (id, task_id)
);

CREATE TABLE attempt (
    id uuid PRIMARY KEY,
    step_id uuid NOT NULL REFERENCES task_step(id),
    recovery_id uuid NOT NULL REFERENCES recovery_batch(id),
    try_no integer NOT NULL CHECK (try_no > 0),
    can_write boolean NOT NULL DEFAULT false,
    CONSTRAINT uq_attempt_step_id UNIQUE (step_id, id),
    CONSTRAINT uq_attempt_no UNIQUE (step_id, try_no)
);

CREATE TABLE operation_task (
    operation_id uuid NOT NULL REFERENCES operation(id),
    task_id uuid NOT NULL REFERENCES task(id),
    relation_key text NOT NULL,
    PRIMARY KEY (operation_id, task_id, relation_key)
);

CREATE TABLE grant_identity (
    grant_id uuid NOT NULL,
    account_id uuid NOT NULL,
    person_id uuid NOT NULL,
    scope_id uuid NOT NULL,
    scope_kind text NOT NULL CHECK (scope_kind IN ('account','role','member')),
    scoped_account uuid,
    base_rev bigint NOT NULL CHECK (base_rev > 0),
    PRIMARY KEY (grant_id, scope_id),
    FOREIGN KEY (grant_id, account_id, person_id)
        REFERENCES task_grant(id, account_id, person_id),
    FOREIGN KEY (scope_id, person_id, scope_kind)
        REFERENCES identity_scope(id, person_id, kind),
    FOREIGN KEY (scope_id, scoped_account) REFERENCES identity_scope(id, account_id),
    FOREIGN KEY (scope_id, base_rev) REFERENCES identity_decision(scope_id, rev),
    CHECK ((scope_kind = 'member' AND scoped_account IS NULL) OR
           (scope_kind <> 'member' AND scoped_account IS NOT NULL
            AND scoped_account = account_id))
);

CREATE TABLE grant_revocation (
    grant_id uuid PRIMARY KEY REFERENCES task_grant(id),
    reason_ref uuid NOT NULL REFERENCES evidence(id),
    revoked_at timestamptz NOT NULL
);

ALTER TABLE identity_scope ADD CONSTRAINT fk_live_identity
    FOREIGN KEY (id, current_rev) REFERENCES identity_decision(scope_id, rev);

CREATE UNIQUE INDEX ux_attempt_writer
    ON attempt (step_id) WHERE can_write;

CREATE INDEX ix_task_ready ON task (ready_at, id) WHERE status = 'queued';

CREATE INDEX ix_live_sessions ON web_session (account_id, idle_until)
    WHERE revoked_at IS NULL;

CREATE UNIQUE INDEX uq_account_or_role ON identity_scope (account_id, kind, scope_key)
    WHERE account_id IS NOT NULL;

CREATE UNIQUE INDEX uq_person_group ON identity_scope (scope_key, person_id)
    WHERE kind = 'member';

CREATE INDEX ix_grant_identity_impact ON grant_identity (scope_id, base_rev, grant_id);
