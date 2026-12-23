CREATE TABLE solution_version (
    id uuid PRIMARY KEY,
    question_ref uuid NOT NULL REFERENCES version_ref(id),
    revision bigint NOT NULL CHECK (revision > 0),
    body_ref uuid NOT NULL REFERENCES version_ref(id),
    basis_ref uuid NOT NULL REFERENCES evidence(id),
    UNIQUE (question_ref, revision)
);;

CREATE TABLE work (
    id uuid PRIMARY KEY,
    brief_ref uuid NOT NULL REFERENCES version_ref(id),
    plan_ref uuid NOT NULL REFERENCES version_ref(id),
    channel text NOT NULL CHECK (btrim(channel) <> ''),
    item_no bigint NOT NULL CHECK (item_no > 0),
    revision bigint NOT NULL CHECK (revision > 0),
    UNIQUE (plan_ref,
    channel,
    item_no),
    UNIQUE (id,channel)
);;

CREATE TABLE domain_event (
    source text NOT NULL, event_id uuid NOT NULL,
    event_type text NOT NULL,
    schema_version integer NOT NULL CHECK (schema_version > 0),
    object_type text NOT NULL, object_id uuid NOT NULL,
    seq bigint NOT NULL CHECK (seq > 0),
    revision bigint NOT NULL CHECK (revision > 0),
    occurred_at timestamptz, received_at timestamptz,
    recorded_at timestamptz NOT NULL,
    actor_ref uuid NOT NULL REFERENCES evidence(id),
    correlation_id uuid NOT NULL, causation_id uuid NOT NULL,
    data_ref uuid NOT NULL REFERENCES version_ref(id),
    PRIMARY KEY (source, event_id),
    UNIQUE (source, object_type, object_id, seq),
    CHECK (event_type <> 'DeliveryConfirmed' OR occurred_at IS NOT NULL)
);;

CREATE TABLE trial_check (
    id uuid PRIMARY KEY,
    template_ref uuid NOT NULL REFERENCES version_ref(id),
    format_key text NOT NULL CHECK (btrim(format_key) <> ''),
    aspect text NOT NULL CHECK (btrim(aspect) <> ''),
    trial_ref uuid NOT NULL REFERENCES version_ref(id),
    accepted boolean NOT NULL,
    proof_ref uuid NOT NULL REFERENCES evidence(id),
    UNIQUE (template_ref,format_key,aspect,trial_ref)
);;

CREATE TABLE tutor_thread (
    id uuid PRIMARY KEY,
    person_id uuid NOT NULL REFERENCES person(id),
    class_id uuid NOT NULL REFERENCES scope_object(id)
);;

CREATE TABLE draft_version (
    id uuid PRIMARY KEY,
    work_id uuid NOT NULL,
    revision bigint NOT NULL CHECK (revision > 0),
    maker_id uuid NOT NULL REFERENCES person(id),
    body_ref uuid NOT NULL REFERENCES version_ref(id),
    selection_ref uuid NOT NULL REFERENCES evidence(id),
    UNIQUE (work_id, revision),
    FOREIGN KEY (work_id) REFERENCES work(id),
    UNIQUE (work_id,id)
);;

CREATE TABLE duty (
    id uuid PRIMARY KEY,
    source text NOT NULL, event_id uuid NOT NULL, receiver text NOT NULL,
    kind text NOT NULL, effect_key text NOT NULL,
    target_ref uuid NOT NULL REFERENCES version_ref(id),
    FOREIGN KEY (source, event_id) REFERENCES domain_event(source, event_id),
    UNIQUE (source, event_id, receiver, kind, effect_key),
    UNIQUE (id, receiver, source, event_id, kind, effect_key, target_ref),
    CONSTRAINT uq_duty_destination
    UNIQUE (id, receiver, kind, effect_key, target_ref)
);;

CREATE TABLE media_product (
    id uuid PRIMARY KEY,
    work_id uuid REFERENCES work(id),
    recipe_ref uuid NOT NULL REFERENCES version_ref(id)
);;

CREATE TABLE thread_control (
    thread_id uuid NOT NULL REFERENCES tutor_thread(id),
    revision bigint NOT NULL CHECK (revision > 0),
    taken boolean NOT NULL,
    actor_id uuid NOT NULL REFERENCES person(id),
    proof_ref uuid NOT NULL REFERENCES evidence(id),
    PRIMARY KEY (thread_id,revision)
);;

CREATE TABLE media_version (
    id uuid PRIMARY KEY,
    product_id uuid NOT NULL,
    revision bigint NOT NULL CHECK (revision > 0),
    aspect text NOT NULL CHECK (btrim(aspect) <> ''),
    production_ref uuid NOT NULL REFERENCES version_ref(id),
    output_ref uuid NOT NULL REFERENCES asset_version(id),
    checked_ref uuid NOT NULL REFERENCES evidence(id),
    UNIQUE (product_id, revision),
    FOREIGN KEY (product_id) REFERENCES media_product(id)
);;

CREATE TABLE tutor_question (
    id uuid PRIMARY KEY,
    thread_id uuid NOT NULL,
    ctrl_rev bigint NOT NULL CHECK (ctrl_rev > 0),
    question_ref uuid NOT NULL REFERENCES version_ref(id),
    eligibility_ref uuid NOT NULL REFERENCES evidence(id),
    FOREIGN KEY (thread_id,ctrl_rev) REFERENCES thread_control(thread_id,revision)
);;

CREATE TABLE answer_version (
    id uuid PRIMARY KEY,
    question_id uuid NOT NULL,
    revision bigint NOT NULL CHECK (revision > 0),
    body_ref uuid NOT NULL REFERENCES version_ref(id),
    controls_ref uuid NOT NULL REFERENCES evidence(id),
    UNIQUE (question_id, revision),
    FOREIGN KEY (question_id) REFERENCES tutor_question(id)
);;

CREATE TABLE edition (
    id uuid PRIMARY KEY,
    work_id uuid NOT NULL,
    channel text NOT NULL CHECK (btrim(channel) <> ''),
    draft_id uuid NOT NULL,
    media_id uuid REFERENCES media_version(id),
    final_ref uuid NOT NULL REFERENCES version_ref(id),
    playback_ref uuid NOT NULL REFERENCES evidence(id),
    trial_id uuid NOT NULL REFERENCES trial_check(id),
    UNIQUE (work_id,channel,final_ref),
    UNIQUE (id,channel),
    FOREIGN KEY (work_id,channel) REFERENCES work(id,channel),
    FOREIGN KEY (work_id,draft_id) REFERENCES draft_version(work_id,id)
);;

CREATE TABLE use_target (
    id uuid PRIMARY KEY,
    draft_version_id uuid UNIQUE REFERENCES draft_version(id),
    media_version_id uuid UNIQUE REFERENCES media_version(id),
    solution_version_id uuid UNIQUE REFERENCES solution_version(id),
    answer_version_id uuid UNIQUE REFERENCES answer_version(id),
    manifest_ref uuid NOT NULL REFERENCES evidence(id),
    expected_count integer NOT NULL CHECK (expected_count >= 0),
    checked_ref uuid REFERENCES evidence(id),
    CHECK (num_nonnulls(draft_version_id, media_version_id,
                        solution_version_id, answer_version_id) = 1)
);;

CREATE TABLE edition_maker (
    edition_id uuid NOT NULL REFERENCES edition(id),
    person_id uuid NOT NULL REFERENCES person(id),
    PRIMARY KEY (edition_id,person_id)
);;

CREATE TABLE submission (
    id uuid PRIMARY KEY,
    edition_id uuid NOT NULL,
    channel text NOT NULL CHECK (btrim(channel) <> ''),
    manifest_ref uuid NOT NULL REFERENCES evidence(id),
    expected_count integer NOT NULL CHECK (expected_count >= 0),
    submitted_at timestamptz NOT NULL,
    FOREIGN KEY (edition_id,channel) REFERENCES edition(id,channel),
    UNIQUE (id,edition_id,channel)
);;

CREATE TABLE actual_use (
    id uuid PRIMARY KEY,
    target_id uuid NOT NULL REFERENCES use_target(id),
    slot_key text NOT NULL CHECK (btrim(slot_key) <> ''),
    pos integer NOT NULL CHECK (pos > 0),
    asset_version_id uuid NOT NULL,
    location_id uuid NOT NULL,
    scope_id uuid NOT NULL,
    rev bigint NOT NULL,
    basis_ref uuid NOT NULL REFERENCES evidence(id),
    UNIQUE (target_id, slot_key, pos),
    UNIQUE (id, scope_id, location_id),
    FOREIGN KEY (location_id, asset_version_id)
        REFERENCES location(id, asset_version_id),
    FOREIGN KEY (scope_id, asset_version_id)
        REFERENCES permit_scope(id, asset_version_id),
    FOREIGN KEY (scope_id, rev) REFERENCES permit_decision(scope_id, rev),
    CONSTRAINT uq_use_basis UNIQUE (id, basis_ref),
    UNIQUE (target_id,id)
);;

CREATE TABLE approval (
    id uuid PRIMARY KEY,
    submission_id uuid NOT NULL REFERENCES submission(id),
    revision bigint NOT NULL CHECK (revision > 0),
    reviewer_id uuid NOT NULL REFERENCES person(id),
    accepted boolean NOT NULL,
    proof_ref uuid NOT NULL REFERENCES evidence(id),
    UNIQUE (submission_id,revision),
    UNIQUE (id,submission_id,accepted)
);;

CREATE TABLE use_parent (
    child_use_id uuid NOT NULL,
    parent_use_id uuid NOT NULL,
    scope_id uuid NOT NULL, location_id uuid NOT NULL,
    mapping_ref uuid NOT NULL REFERENCES evidence(id),
    PRIMARY KEY (child_use_id, parent_use_id),
    CHECK (child_use_id <> parent_use_id),
    FOREIGN KEY (child_use_id, scope_id, location_id)
        REFERENCES actual_use(id, scope_id, location_id),
    FOREIGN KEY (parent_use_id, scope_id, location_id)
        REFERENCES actual_use(id, scope_id, location_id)
);;

CREATE TABLE delivery (
    id uuid PRIMARY KEY,
    submission_id uuid NOT NULL,
    edition_id uuid NOT NULL,
    channel text NOT NULL CHECK (btrim(channel) <> ''),
    approval_id uuid NOT NULL,
    signed boolean NOT NULL CHECK (signed),
    snapshot_ref uuid NOT NULL REFERENCES evidence(id),
    duty_id uuid NOT NULL REFERENCES duty(id) UNIQUE,
    non_delivery_ref uuid,
    FOREIGN KEY (submission_id,edition_id,channel) REFERENCES submission(id,edition_id,channel),
    FOREIGN KEY (approval_id,submission_id,signed) REFERENCES approval(id,submission_id,accepted),
    negative_kind text NOT NULL DEFAULT 'no_delivery' CHECK (negative_kind='no_delivery')
);;

CREATE TABLE submission_item (
    submission_id uuid NOT NULL REFERENCES submission(id),
    pos bigint NOT NULL CHECK (pos > 0),
    target_id uuid NOT NULL,
    use_id uuid NOT NULL,
    PRIMARY KEY (submission_id,pos),
    UNIQUE (submission_id,use_id),
    FOREIGN KEY (target_id,use_id) REFERENCES actual_use(target_id,id)
);;

CREATE TABLE delivery_observation (
    id uuid PRIMARY KEY,
    delivery_id uuid NOT NULL REFERENCES delivery(id),
    source_key text NOT NULL CHECK (btrim(source_key) <> ''),
    message_key text NOT NULL CHECK (btrim(message_key) <> ''),
    verdict text NOT NULL CHECK (verdict IN ('matched','no_delivery','unknown','mismatch')),
    occurred_at timestamptz,
    recorded_at timestamptz NOT NULL,
    proof_ref uuid NOT NULL REFERENCES evidence(id),
    UNIQUE (delivery_id,source_key,message_key),
    UNIQUE (delivery_id,id,verdict,occurred_at),
    UNIQUE (delivery_id,id,verdict)
);;

CREATE TABLE withdrawal (
    delivery_id uuid PRIMARY KEY REFERENCES delivery(id),
    request_ref uuid NOT NULL REFERENCES evidence(id),
    receipt_ref uuid REFERENCES evidence(id)
);;

ALTER TABLE delivery ADD CONSTRAINT fk_non_delivery FOREIGN KEY (id,non_delivery_ref,negative_kind) REFERENCES delivery_observation(delivery_id,id,verdict);

CREATE INDEX ix_use_scope ON actual_use (scope_id, rev, target_id);

CREATE INDEX ix_use_downstream ON use_parent (parent_use_id, child_use_id);

CREATE UNIQUE INDEX uq_delivery_guard ON delivery (edition_id,channel) WHERE non_delivery_ref IS NULL;

CREATE INDEX ix_use_approval ON submission_item (use_id,submission_id);

CREATE INDEX ix_observation_time ON delivery_observation (delivery_id,recorded_at);

CREATE INDEX ix_thread_subject ON tutor_thread (person_id,class_id);
