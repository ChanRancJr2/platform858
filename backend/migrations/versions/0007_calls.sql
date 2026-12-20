CREATE TABLE task_budget (
    task_id uuid PRIMARY KEY REFERENCES task(id),
    calls integer NOT NULL CHECK (calls > 0),
    input_bytes bigint NOT NULL CHECK (input_bytes > 0),
    output_units bigint NOT NULL CHECK (output_units > 0)
);
CREATE TABLE step_budget (
    step_id uuid PRIMARY KEY, task_id uuid NOT NULL REFERENCES task_budget(task_id),
    calls integer NOT NULL CHECK (calls > 0),
    input_bytes bigint NOT NULL CHECK (input_bytes > 0),
    output_units bigint NOT NULL CHECK (output_units > 0),
    FOREIGN KEY (step_id,task_id) REFERENCES task_step(id,task_id)
);
CREATE TABLE logical_action (
    id uuid PRIMARY KEY, step_id uuid NOT NULL REFERENCES step_budget(step_id),
    slot_key text NOT NULL CHECK (slot_key IN ('draft','review')),
    input_digest text NOT NULL CHECK (length(input_digest)=64),
    UNIQUE (step_id,slot_key), UNIQUE (step_id,id)
);
CREATE TABLE model_call (
    id uuid PRIMARY KEY, step_id uuid NOT NULL, attempt_id uuid NOT NULL,
    action_id uuid NOT NULL, retrieval_id uuid NOT NULL REFERENCES retrieval(id),
    mode text NOT NULL CHECK (mode IN ('cumulative','delta','final')),
    input_bytes integer NOT NULL CHECK (input_bytes>0),
    output_limit integer NOT NULL CHECK (output_limit>0),
    item_count integer NOT NULL CHECK (item_count>0),
    recorded_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    FOREIGN KEY (step_id,attempt_id) REFERENCES attempt(step_id,id),
    FOREIGN KEY (step_id,action_id) REFERENCES logical_action(step_id,id),
    released boolean NOT NULL DEFAULT false,
    UNIQUE (attempt_id, action_id),
    UNIQUE (id,retrieval_id)
);
CREATE UNIQUE INDEX ux_active_action ON model_call(action_id) WHERE NOT released;
CREATE TABLE call_input (
    call_id uuid NOT NULL, retrieval_id uuid NOT NULL,
    lane text NOT NULL CHECK (lane='basis'), pos integer NOT NULL CHECK(pos>0),
    item_digest text NOT NULL CHECK (length(item_digest)=64),
    PRIMARY KEY (call_id,pos),
    FOREIGN KEY (call_id,retrieval_id) REFERENCES model_call(id,retrieval_id),
    FOREIGN KEY (retrieval_id,lane,pos) REFERENCES retrieval_item(retrieval_id,lane,pos)
);
CREATE TABLE budget_hold (
    call_id uuid PRIMARY KEY REFERENCES model_call(id),
    reserved integer NOT NULL CHECK (reserved>0)
);
CREATE TABLE budget_check (
    id uuid PRIMARY KEY, step_id uuid NOT NULL REFERENCES step_budget(step_id),
    slot_key text NOT NULL, requested integer NOT NULL CHECK (requested>0),
    outcome text NOT NULL CHECK (outcome IN ('reserved','denied','blocked')),
    recorded_at timestamptz NOT NULL DEFAULT statement_timestamp()
);
CREATE TABLE call_event (
    call_id uuid NOT NULL REFERENCES model_call(id),
    kind text NOT NULL CHECK (kind IN ('sent','accepted','started','timeout','completed','failed')),
    proof text NOT NULL CHECK (length(proof)=64),
    recorded_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    PRIMARY KEY (call_id,kind)
);
CREATE UNIQUE INDEX ux_one_outcome ON call_event(call_id) WHERE kind IN ('completed','failed');
CREATE TABLE usage_entry (
    call_id uuid NOT NULL REFERENCES model_call(id), seq integer NOT NULL CHECK (seq>0),
    amount bigint NOT NULL CHECK (amount>=0), is_final boolean NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    PRIMARY KEY (call_id,seq,amount,is_final)
);
CREATE TABLE candidate_handoff (
    id uuid PRIMARY KEY, result_id uuid NOT NULL UNIQUE, call_id uuid NOT NULL UNIQUE,
    retrieval_id uuid NOT NULL, result_digest text NOT NULL CHECK(length(result_digest)=64),
    accepted_ref uuid UNIQUE, recorded_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    FOREIGN KEY (call_id,retrieval_id) REFERENCES model_call(id,retrieval_id)
);
CREATE TABLE retry_decision (
    original_id uuid PRIMARY KEY, failure text NOT NULL CHECK (failure='failed'),
    actor_id uuid NOT NULL REFERENCES person(id), step_id uuid NOT NULL,
    new_attempt uuid NOT NULL UNIQUE, revision bigint NOT NULL CHECK (revision>0),
    recorded_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    FOREIGN KEY (original_id,failure) REFERENCES call_event(call_id,kind),
    FOREIGN KEY (step_id,new_attempt) REFERENCES attempt(step_id,id)
);
