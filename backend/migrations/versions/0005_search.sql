CREATE TABLE allowed_set (
    id uuid PRIMARY KEY,
    release_id uuid NOT NULL REFERENCES version_ref(id),
    ceiling_ref uuid NOT NULL REFERENCES version_ref(id),
    digest text NOT NULL CHECK (length(digest) = 64),
    member_count integer NOT NULL CHECK (member_count > 0)
);
CREATE TABLE allowed_source (
    set_id uuid NOT NULL REFERENCES allowed_set(id),
    asset_version_id uuid NOT NULL,
    scope_id uuid NOT NULL, rev bigint NOT NULL,
    PRIMARY KEY (set_id, asset_version_id),
    FOREIGN KEY (scope_id, asset_version_id) REFERENCES permit_scope(id, asset_version_id),
    FOREIGN KEY (scope_id, rev) REFERENCES permit_decision(scope_id, rev)
);
CREATE INDEX ix_allowed_scope ON allowed_source(scope_id, rev);
CREATE TABLE allowed_member (
    set_id uuid NOT NULL, asset_version_id uuid NOT NULL,
    chunk_id uuid NOT NULL, location_id uuid NOT NULL,
    PRIMARY KEY (set_id, chunk_id),
    FOREIGN KEY (set_id, asset_version_id) REFERENCES allowed_source(set_id, asset_version_id),
    FOREIGN KEY (chunk_id, asset_version_id, location_id)
        REFERENCES chunk(id, asset_version_id, location_id)
);
CREATE TABLE retrieval (
    id uuid PRIMARY KEY,
    task_id uuid NOT NULL, step_id uuid NOT NULL, attempt_id uuid NOT NULL UNIQUE,
    set_id uuid NOT NULL UNIQUE REFERENCES allowed_set(id),
    strategy text NOT NULL CHECK (btrim(strategy) <> ''),
    channel text NOT NULL CHECK (channel IN ('XHS','DY','WX','ZH','BILI')),
    copy_digest text NOT NULL CHECK (length(copy_digest) = 64),
    checked_at timestamptz NOT NULL,
    FOREIGN KEY (step_id, task_id) REFERENCES task_step(id, task_id),
    FOREIGN KEY (step_id, attempt_id) REFERENCES attempt(step_id, id),
    UNIQUE (id, set_id)
);
CREATE TABLE retrieval_item (
    retrieval_id uuid NOT NULL, set_id uuid NOT NULL,
    lane text NOT NULL CHECK (lane IN ('lexical','cosine','fused','basis')),
    pos integer NOT NULL CHECK (pos > 0),
    chunk_id uuid NOT NULL, score double precision,
    PRIMARY KEY (retrieval_id, lane, pos),
    UNIQUE (retrieval_id, lane, chunk_id),
    FOREIGN KEY (retrieval_id, set_id) REFERENCES retrieval(id, set_id),
    FOREIGN KEY (set_id, chunk_id) REFERENCES allowed_member(set_id, chunk_id),
    CHECK ((lane='basis' AND score IS NULL)
        OR (lane<>'basis' AND score IS NOT NULL AND score > 0 AND score < 'Infinity'::float8))
);
