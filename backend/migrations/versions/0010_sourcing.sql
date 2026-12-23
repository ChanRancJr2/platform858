CREATE TABLE service_result (
    operation_id uuid PRIMARY KEY REFERENCES operation(id),
    plan_ref uuid NOT NULL REFERENCES version_ref(id),
    subject_id uuid NOT NULL,
    duty text NOT NULL CHECK (btrim(duty)<>''),
    action text NOT NULL CHECK (btrim(action)<>''),
    resource_id uuid NOT NULL,
    revision bigint NOT NULL CHECK (revision>0),
    state text NOT NULL CHECK (btrim(state)<>''),
    recorded_at timestamptz NOT NULL
);

CREATE INDEX ix_service_result ON service_result (plan_ref,subject_id,action);

CREATE TABLE source_vote (
    id uuid PRIMARY KEY,
    scope_id uuid NOT NULL,
    asset_version_id uuid NOT NULL,
    process_id uuid NOT NULL,
    process_rev bigint NOT NULL,
    target_rev bigint NOT NULL CHECK (target_rev>0),
    lane text NOT NULL CHECK (lane IN ('facts','file')),
    seq bigint NOT NULL CHECK (seq>0),
    signer uuid NOT NULL REFERENCES person(id),
    accepted boolean NOT NULL,
    reason text NOT NULL CHECK (length(btrim(reason)) BETWEEN 1 AND 180),
    packet_ref uuid NOT NULL REFERENCES desk_document(version_id),
    permit_rev bigint,
    recorded_at timestamptz NOT NULL,
    UNIQUE (scope_id,target_rev,lane,seq),
    CHECK (process_id<>scope_id),
    CHECK ((lane='file' AND accepted)=(permit_rev IS NOT NULL)),
    CHECK (permit_rev=target_rev),
    FOREIGN KEY (scope_id,asset_version_id) REFERENCES permit_scope(id,asset_version_id),
    FOREIGN KEY (process_id,asset_version_id) REFERENCES permit_scope(id,asset_version_id),
    FOREIGN KEY (process_id,process_rev) REFERENCES permit_decision(scope_id,rev),
    FOREIGN KEY (scope_id,permit_rev) REFERENCES permit_decision(scope_id,rev)
);

CREATE UNIQUE INDEX uq_source_vote_approved ON source_vote (scope_id,target_rev,lane) WHERE accepted;
CREATE UNIQUE INDEX uq_source_vote_person ON source_vote (scope_id,target_rev,signer) WHERE accepted;

CREATE TABLE editorial_suggestion (
    id uuid PRIMARY KEY REFERENCES desk_document(version_id),
    work_id uuid NOT NULL,
    draft_id uuid NOT NULL,
    author_id uuid NOT NULL REFERENCES person(id),
    recorded_at timestamptz NOT NULL,
    UNIQUE (work_id,id),
    FOREIGN KEY (work_id,draft_id) REFERENCES draft_version(work_id,id)
);

CREATE INDEX ix_ed_suggestion ON editorial_suggestion (work_id,recorded_at);

CREATE TABLE field_adoption (
    work_id uuid NOT NULL,
    suggestion_id uuid NOT NULL,
    draft_id uuid NOT NULL,
    field_key text NOT NULL CHECK (field_key IN ('title','copy','action','subtitle')),
    PRIMARY KEY (draft_id,field_key),
    FOREIGN KEY (work_id,suggestion_id) REFERENCES editorial_suggestion(work_id,id),
    FOREIGN KEY (work_id,draft_id) REFERENCES draft_version(work_id,id)
)
