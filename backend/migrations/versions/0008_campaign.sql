CREATE TABLE delivery_confirmation (
    id uuid PRIMARY KEY,
    delivery_id uuid NOT NULL REFERENCES delivery(id),
    obs_id uuid NOT NULL,
    verdict text NOT NULL CHECK (verdict='matched'),
    occurred_at timestamptz NOT NULL,
    revision bigint NOT NULL CHECK (revision > 0),
    recorded_at timestamptz NOT NULL,
    proof_ref uuid NOT NULL REFERENCES evidence(id),
    UNIQUE (delivery_id,id),
    UNIQUE (delivery_id,revision),
    UNIQUE (delivery_id,obs_id),
    FOREIGN KEY (delivery_id,obs_id,verdict,occurred_at) REFERENCES delivery_observation(delivery_id,id,verdict,occurred_at)
);

CREATE TABLE channel_observation (
    confirmation_id uuid NOT NULL REFERENCES delivery_confirmation(id),
    hours integer NOT NULL CHECK (hours IN (24,72)),
    metric text NOT NULL CHECK (btrim(metric) <> ''),
    revision bigint NOT NULL CHECK (revision > 0),
    value bigint,
    proof_ref uuid NOT NULL REFERENCES evidence(id),
    PRIMARY KEY (confirmation_id,hours,metric,revision)
);

CREATE TABLE prospect (
    id uuid PRIMARY KEY,
    org_id uuid NOT NULL,
    basis_ref uuid NOT NULL REFERENCES evidence(id),
    UNIQUE (org_id,id)
);

CREATE TABLE contact (
    id uuid PRIMARY KEY,
    channel text NOT NULL CHECK (btrim(channel) <> ''),
    work_id uuid REFERENCES work(id),
    occurred_at timestamptz NOT NULL,
    basis_ref uuid NOT NULL REFERENCES evidence(id)
);

CREATE TABLE consultation (
    id uuid PRIMARY KEY,
    prospect_id uuid NOT NULL REFERENCES prospect(id),
    handler_id uuid NOT NULL REFERENCES person(id),
    revision bigint NOT NULL CHECK (revision > 0),
    UNIQUE (id,prospect_id)
);

CREATE TABLE contact_link (
    contact_id uuid NOT NULL REFERENCES contact(id),
    revision bigint NOT NULL CHECK (revision > 0),
    prospect_id uuid NOT NULL REFERENCES prospect(id),
    consultation_id uuid REFERENCES consultation(id),
    active boolean NOT NULL,
    proof_ref uuid NOT NULL REFERENCES evidence(id),
    PRIMARY KEY (contact_id,revision),
    FOREIGN KEY (consultation_id,prospect_id) REFERENCES consultation(id,prospect_id)
);

CREATE TABLE handler_change (
    consultation_id uuid NOT NULL REFERENCES consultation(id),
    revision bigint NOT NULL CHECK (revision > 0),
    old_id uuid NOT NULL REFERENCES person(id),
    new_id uuid NOT NULL REFERENCES person(id),
    receipt_ref uuid NOT NULL REFERENCES evidence(id),
    PRIMARY KEY (consultation_id,revision),
    CHECK (old_id <> new_id)
);

CREATE TABLE enrollment_case (
    id uuid PRIMARY KEY,
    org_id uuid NOT NULL,
    term_id uuid NOT NULL,
    course_id uuid NOT NULL,
    prospect_id uuid NOT NULL,
    FOREIGN KEY (term_id,org_id) REFERENCES scope_object(id,org_id),
    FOREIGN KEY (course_id,org_id) REFERENCES scope_object(id,org_id),
    FOREIGN KEY (org_id,prospect_id) REFERENCES prospect(org_id,id),
    UNIQUE (org_id,term_id,course_id,prospect_id),
    UNIQUE (org_id,id)
);

CREATE TABLE case_decision (
    id uuid PRIMARY KEY,
    case_id uuid NOT NULL REFERENCES enrollment_case(id),
    kind text NOT NULL CHECK (kind IN ('enrollment','attribution')),
    revision bigint NOT NULL CHECK (revision > 0),
    outcome text NOT NULL CHECK (btrim(outcome) <> ''),
    channel text,
    work_id uuid REFERENCES work(id),
    actor_id uuid NOT NULL REFERENCES person(id),
    reviewer_id uuid REFERENCES person(id),
    basis_ref uuid NOT NULL REFERENCES evidence(id),
    recorded_at timestamptz NOT NULL,
    UNIQUE (case_id,kind,revision),
    CHECK (reviewer_id IS NULL OR reviewer_id <> actor_id),
    CHECK (work_id IS NULL OR channel IS NOT NULL)
);

CREATE TABLE voucher_report (
    id uuid PRIMARY KEY,
    evidence_ref uuid NOT NULL REFERENCES evidence(id),
    received_at timestamptz NOT NULL,
    reporter_id uuid NOT NULL REFERENCES person(id)
);

CREATE TABLE voucher (
    id uuid PRIMARY KEY,
    org_id uuid NOT NULL,
    namespace_id uuid NOT NULL,
    original_no text COLLATE "C" NOT NULL CHECK (btrim(original_no) <> ''),
    case_id uuid NOT NULL,
    direction text NOT NULL CHECK (direction IN ('in','refund')),
    cents bigint NOT NULL CHECK (cents > 0),
    original_id uuid,
    parent_direction text NOT NULL DEFAULT 'in' CHECK (parent_direction='in'),
    report_id uuid NOT NULL REFERENCES voucher_report(id) UNIQUE,
    FOREIGN KEY (namespace_id,org_id) REFERENCES scope_object(id,org_id),
    FOREIGN KEY (org_id,case_id) REFERENCES enrollment_case(org_id,id),
    UNIQUE (org_id,namespace_id,original_no),
    UNIQUE (id,case_id,direction),
    FOREIGN KEY (original_id,case_id,parent_direction) REFERENCES voucher(id,case_id,direction),
    CHECK ((direction='refund') = (original_id IS NOT NULL))
);

CREATE TABLE voucher_decision (
    id uuid PRIMARY KEY,
    voucher_id uuid NOT NULL REFERENCES voucher(id),
    revision bigint NOT NULL CHECK (revision > 0),
    action text NOT NULL CHECK (action IN ('reserve','release','accept','reject','reverse')),
    actor_id uuid NOT NULL REFERENCES person(id),
    evidence_ref uuid NOT NULL REFERENCES evidence(id),
    recorded_at timestamptz NOT NULL,
    UNIQUE (voucher_id,revision),
    UNIQUE (voucher_id,id,action)
);

CREATE TABLE voucher_conflict (
    id uuid PRIMARY KEY,
    report_id uuid NOT NULL REFERENCES voucher_report(id),
    existing_id uuid NOT NULL REFERENCES voucher(id),
    original_actor uuid NOT NULL REFERENCES person(id),
    reviewer_id uuid REFERENCES person(id),
    resolution_ref uuid REFERENCES evidence(id),
    UNIQUE (report_id,existing_id),
    CHECK ((reviewer_id IS NULL) = (resolution_ref IS NULL)),
    CHECK (reviewer_id IS NULL OR reviewer_id <> original_actor)
);

CREATE TABLE ledger_entry (
    id uuid PRIMARY KEY,
    voucher_id uuid NOT NULL REFERENCES voucher(id),
    decision_id uuid NOT NULL,
    action text NOT NULL CHECK (action IN ('accept','reverse')),
    reverses uuid,
    prior_action text NOT NULL DEFAULT 'accept' CHECK (prior_action='accept'),
    receipt_ref uuid NOT NULL REFERENCES evidence(id) UNIQUE,
    occurred_at timestamptz NOT NULL,
    recorded_at timestamptz NOT NULL,
    FOREIGN KEY (voucher_id,decision_id,action) REFERENCES voucher_decision(voucher_id,id,action),
    UNIQUE (voucher_id,action),
    UNIQUE (voucher_id,id,action),
    FOREIGN KEY (voucher_id,reverses,prior_action) REFERENCES ledger_entry(voucher_id,id,action),
    CHECK ((action='reverse') = (reverses IS NOT NULL))
);

CREATE INDEX ix_case_vouchers ON voucher (case_id);
CREATE INDEX ix_original_vouchers ON voucher (original_id);
CREATE INDEX ix_links_prospect ON contact_link (prospect_id);
