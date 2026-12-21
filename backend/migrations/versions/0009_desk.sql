CREATE TABLE desk_document (
    version_id uuid PRIMARY KEY REFERENCES version_ref(id),
    body jsonb NOT NULL CHECK (jsonb_typeof(body)='object' AND octet_length(body::text)<=65536)
);

CREATE TABLE desk_result (
    operation_id uuid PRIMARY KEY REFERENCES operation(id),
    plan_ref uuid NOT NULL REFERENCES version_ref(id),
    work_id uuid REFERENCES work(id),
    case_id uuid REFERENCES enrollment_case(id),
    resource_id uuid NOT NULL,
    action text NOT NULL CHECK (btrim(action)<>''),
    revision bigint NOT NULL CHECK (revision>0),
    state text NOT NULL CHECK (btrim(state)<>''),
    note text CHECK (length(note)<=500),
    recorded_at timestamptz NOT NULL,
    CHECK (num_nonnulls(work_id,case_id)=1)
);

CREATE INDEX ix_desk_work ON desk_result (work_id,revision,action);
CREATE INDEX ix_desk_case ON desk_result (case_id,action)
