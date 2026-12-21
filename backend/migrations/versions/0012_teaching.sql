CREATE TABLE receiver_event (
    receiver text NOT NULL, source text NOT NULL, event_id uuid NOT NULL,
    observed_ref uuid NOT NULL REFERENCES evidence(id),
    PRIMARY KEY (receiver, source, event_id),
    FOREIGN KEY (source, event_id) REFERENCES domain_event(source, event_id)
);

CREATE TABLE receiver_effect (
    receiver text NOT NULL, kind text NOT NULL, effect_key text NOT NULL,
    target_ref uuid NOT NULL REFERENCES version_ref(id),
    proof_ref uuid NOT NULL REFERENCES evidence(id),
    PRIMARY KEY (receiver, kind, effect_key),
    UNIQUE (receiver, kind, effect_key, target_ref)
);

CREATE TABLE duty_receipt (
    duty_id uuid PRIMARY KEY,
    receiver text NOT NULL, source text NOT NULL, event_id uuid NOT NULL,
    kind text NOT NULL, effect_key text NOT NULL, target_ref uuid NOT NULL,
    receipt_ref uuid NOT NULL REFERENCES evidence(id),
    FOREIGN KEY (duty_id, receiver, source, event_id, kind, effect_key, target_ref)
        REFERENCES duty(id, receiver, source, event_id, kind, effect_key, target_ref),
    FOREIGN KEY (receiver, source, event_id)
        REFERENCES receiver_event(receiver, source, event_id),
    FOREIGN KEY (receiver, kind, effect_key, target_ref)
        REFERENCES receiver_effect(receiver, kind, effect_key, target_ref)
);

CREATE TABLE candidate_version (
    id uuid PRIMARY KEY,
    call_id uuid NOT NULL REFERENCES model_call(id),
    result_ref uuid NOT NULL REFERENCES version_ref(id),
    validation_ref uuid NOT NULL REFERENCES evidence(id),
    UNIQUE (call_id, result_ref),
    UNIQUE (id, call_id)
);

CREATE TABLE exam (
    id uuid PRIMARY KEY,
    paper_ref uuid NOT NULL REFERENCES version_ref(id),
    rubric_ref uuid NOT NULL REFERENCES version_ref(id),
    roster_ref uuid NOT NULL REFERENCES evidence(id)
);

CREATE TABLE exam_member (
    exam_id uuid NOT NULL REFERENCES exam(id),
    person_id uuid NOT NULL REFERENCES person(id),
    notice_ref uuid NOT NULL REFERENCES evidence(id),
    PRIMARY KEY (exam_id,person_id)
);

CREATE TABLE exam_control (
    exam_id uuid NOT NULL,
    person_id uuid NOT NULL,
    revision bigint NOT NULL CHECK (revision > 0),
    blocked boolean NOT NULL,
    proof_ref uuid NOT NULL REFERENCES evidence(id),
    PRIMARY KEY (exam_id,person_id,revision),
    FOREIGN KEY (exam_id,person_id) REFERENCES exam_member(exam_id,person_id)
);

CREATE TABLE paper_receipt (
    id uuid PRIMARY KEY,
    exam_id uuid NOT NULL,
    person_id uuid NOT NULL,
    answer_ref uuid NOT NULL REFERENCES version_ref(id),
    received_at timestamptz NOT NULL,
    receipt_ref uuid NOT NULL REFERENCES evidence(id) UNIQUE,
    duty_id uuid NOT NULL REFERENCES duty(id) UNIQUE,
    UNIQUE (exam_id,person_id),
    UNIQUE (id,exam_id),
    FOREIGN KEY (exam_id,person_id) REFERENCES exam_member(exam_id,person_id),
    UNIQUE (id,person_id)
);

CREATE TABLE rubric_point (
    exam_id uuid NOT NULL REFERENCES exam(id),
    slot bigint NOT NULL CHECK (slot > 0),
    point bigint NOT NULL CHECK (point > 0),
    question_ref uuid NOT NULL REFERENCES version_ref(id),
    max_units bigint NOT NULL CHECK (max_units >= 0),
    PRIMARY KEY (exam_id,slot,point)
);

CREATE TABLE point_decision (
    id uuid PRIMARY KEY,
    receipt_id uuid NOT NULL,
    exam_id uuid NOT NULL,
    slot bigint NOT NULL CHECK (slot > 0),
    point bigint NOT NULL CHECK (point > 0),
    revision bigint NOT NULL CHECK (revision > 0),
    units bigint NOT NULL CHECK (units >= 0),
    teacher_id uuid NOT NULL REFERENCES person(id),
    candidate_id uuid REFERENCES candidate_version(id),
    basis_ref uuid NOT NULL REFERENCES evidence(id),
    FOREIGN KEY (receipt_id,exam_id) REFERENCES paper_receipt(id,exam_id),
    FOREIGN KEY (exam_id,slot,point) REFERENCES rubric_point(exam_id,slot,point),
    UNIQUE (receipt_id,slot,point,revision),
    UNIQUE (receipt_id,slot,point,id)
);

CREATE TABLE grade_sign (
    id uuid PRIMARY KEY,
    receipt_id uuid NOT NULL REFERENCES paper_receipt(id),
    revision bigint NOT NULL CHECK (revision > 0),
    prev_rev bigint,
    teacher_id uuid NOT NULL REFERENCES person(id),
    decision_ref uuid NOT NULL REFERENCES evidence(id) UNIQUE,
    operation_id uuid NOT NULL REFERENCES operation(id) UNIQUE,
    signed_at timestamptz NOT NULL,
    UNIQUE (receipt_id,revision),
    UNIQUE (receipt_id,id),
    FOREIGN KEY (receipt_id,prev_rev) REFERENCES grade_sign(receipt_id,revision),
    CHECK ((revision=1 AND prev_rev IS NULL) OR (revision>1 AND prev_rev IS NOT NULL AND prev_rev=revision-1))
);

CREATE TABLE grade_item (
    receipt_id uuid NOT NULL,
    sign_id uuid NOT NULL,
    slot bigint NOT NULL CHECK (slot > 0),
    point bigint NOT NULL CHECK (point > 0),
    decision_id uuid NOT NULL,
    PRIMARY KEY (sign_id,slot,point),
    FOREIGN KEY (receipt_id,sign_id) REFERENCES grade_sign(receipt_id,id),
    FOREIGN KEY (receipt_id,slot,point,decision_id) REFERENCES point_decision(receipt_id,slot,point,id)
);

CREATE TABLE appeal (
    id uuid PRIMARY KEY,
    receipt_id uuid NOT NULL,
    sign_id uuid NOT NULL,
    filed_ref uuid NOT NULL REFERENCES evidence(id),
    resolved_ref uuid REFERENCES evidence(id),
    new_sign_id uuid,
    duty_id uuid REFERENCES duty(id),
    FOREIGN KEY (receipt_id,sign_id) REFERENCES grade_sign(receipt_id,id),
    FOREIGN KEY (receipt_id,new_sign_id) REFERENCES grade_sign(receipt_id,id),
    CHECK (new_sign_id IS NULL OR (new_sign_id <> sign_id AND resolved_ref IS NOT NULL AND duty_id IS NOT NULL))
);

CREATE TABLE answer_segment (
    answer_id uuid NOT NULL REFERENCES answer_version(id),
    pos bigint NOT NULL CHECK (pos > 0),
    control_ref uuid NOT NULL REFERENCES evidence(id),
    sent_ref uuid REFERENCES evidence(id),
    PRIMARY KEY (answer_id,pos)
);

CREATE TABLE answer_correction (
    old_id uuid NOT NULL REFERENCES answer_version(id),
    revision bigint NOT NULL CHECK (revision > 0),
    new_id uuid REFERENCES answer_version(id),
    reason_ref uuid NOT NULL REFERENCES evidence(id),
    duty_id uuid NOT NULL REFERENCES duty(id),
    PRIMARY KEY (old_id,revision),
    CHECK (new_id IS NULL OR old_id <> new_id)
);

CREATE TABLE practice_item (
    id uuid PRIMARY KEY,
    person_id uuid NOT NULL REFERENCES person(id),
    round_id uuid NOT NULL,
    slot bigint NOT NULL CHECK (slot > 0),
    question_ref uuid NOT NULL REFERENCES version_ref(id),
    sign_id uuid NOT NULL REFERENCES grade_sign(id),
    release_ref uuid NOT NULL REFERENCES evidence(id),
    assigned_at timestamptz NOT NULL,
    recorded_at timestamptz NOT NULL,
    UNIQUE (person_id,round_id,slot),
    UNIQUE (person_id,release_ref,question_ref),
    receipt_id uuid NOT NULL,
    FOREIGN KEY (receipt_id,person_id) REFERENCES paper_receipt(id,person_id),
    FOREIGN KEY (receipt_id,sign_id) REFERENCES grade_sign(receipt_id,id)
);

CREATE TABLE practice_event (
    item_id uuid NOT NULL REFERENCES practice_item(id),
    pos bigint NOT NULL CHECK (pos > 0),
    kind text NOT NULL CHECK (kind IN ('hint','first','correction')),
    proof_ref uuid NOT NULL REFERENCES evidence(id),
    recorded_at timestamptz NOT NULL,
    occurred_at timestamptz,
    PRIMARY KEY (item_id,pos),
    UNIQUE (item_id,pos,kind)
);

CREATE TABLE practice_decision (
    item_id uuid NOT NULL,
    revision bigint NOT NULL CHECK (revision > 0),
    prev_rev bigint,
    answer_pos bigint NOT NULL,
    event_kind text NOT NULL DEFAULT 'first' CHECK (event_kind = 'first'),
    is_correct boolean NOT NULL,
    teacher_id uuid NOT NULL REFERENCES person(id),
    decision_ref uuid NOT NULL UNIQUE REFERENCES evidence(id),
    signed_at timestamptz NOT NULL,
    recorded_at timestamptz NOT NULL,
    PRIMARY KEY (item_id,revision),
    FOREIGN KEY (item_id,answer_pos,event_kind) REFERENCES practice_event(item_id,pos,kind),
    FOREIGN KEY (item_id,prev_rev) REFERENCES practice_decision(item_id,revision),
    CHECK ((revision=1 AND prev_rev IS NULL) OR
           (revision>1 AND prev_rev IS NOT NULL AND prev_rev=revision-1))
);

CREATE INDEX ix_exam_member_person ON exam_member (person_id,exam_id);
CREATE INDEX ix_appeal_receipt ON appeal (receipt_id,sign_id);
CREATE UNIQUE INDEX uq_pending_appeal ON appeal (receipt_id) WHERE resolved_ref IS NULL;
CREATE INDEX ix_practice_receipt ON practice_item (receipt_id,sign_id);
CREATE UNIQUE INDEX uq_practice_first ON practice_event (item_id) WHERE kind='first';
CREATE INDEX ix_practice_events_by_person ON practice_item (person_id,assigned_at);
