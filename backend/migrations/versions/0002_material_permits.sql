CREATE TABLE applicability (
    id uuid PRIMARY KEY,
    org_id uuid NOT NULL,
    kind text NOT NULL CHECK (btrim(kind) <> ''),
    target_id uuid NOT NULL,
    UNIQUE (org_id, kind, target_id)
);

CREATE TABLE asset (
    id uuid PRIMARY KEY,
    org_id uuid NOT NULL,
    source_ref uuid NOT NULL REFERENCES evidence(id)
);

CREATE TABLE asset_version (
    id uuid PRIMARY KEY,
    asset_id uuid NOT NULL,
    version_no bigint NOT NULL CHECK (version_no > 0),
    file_ref uuid NOT NULL,
    digest text NOT NULL CHECK (btrim(digest) <> ''),
    file_kind text NOT NULL CHECK (btrim(file_kind) <> ''),
    duration_ms bigint CHECK (duration_ms > 0),
    page_count integer CHECK (page_count > 0),
    registered_ref uuid NOT NULL REFERENCES evidence(id),
    UNIQUE (asset_id, version_no),
    FOREIGN KEY (asset_id) REFERENCES asset(id)
);

CREATE TABLE location (
    id uuid PRIMARY KEY,
    asset_version_id uuid NOT NULL REFERENCES asset_version(id),
    loc_no integer NOT NULL CHECK (loc_no > 0),
    kind text NOT NULL CHECK (kind IN ('media', 'page')),
    track_no integer, start_ms bigint, end_ms bigint,
    page_no integer, region_ref uuid REFERENCES version_ref(id),
    UNIQUE (asset_version_id, loc_no),
    UNIQUE (id, asset_version_id),
    CHECK ((kind = 'media' AND track_no IS NOT NULL AND track_no > 0
        AND start_ms IS NOT NULL AND end_ms IS NOT NULL
        AND start_ms >= 0 AND start_ms < end_ms
        AND page_no IS NULL AND region_ref IS NULL)
      OR (kind = 'page' AND page_no IS NOT NULL AND page_no > 0
        AND region_ref IS NOT NULL AND track_no IS NULL
        AND start_ms IS NULL AND end_ms IS NULL))
);

CREATE TABLE chunk (
    id uuid PRIMARY KEY,
    asset_version_id uuid NOT NULL,
    location_id uuid NOT NULL,
    parser_ref uuid NOT NULL REFERENCES version_ref(id),
    part_no integer NOT NULL CHECK (part_no > 0),
    content_ref uuid NOT NULL REFERENCES version_ref(id),
    FOREIGN KEY (location_id, asset_version_id)
        REFERENCES location(id, asset_version_id),
    UNIQUE (location_id, parser_ref, part_no),
    UNIQUE (id, asset_version_id, location_id)
);

CREATE TABLE permit_scope (
    id uuid PRIMARY KEY,
    asset_version_id uuid NOT NULL REFERENCES asset_version(id),
    purpose text NOT NULL CHECK (btrim(purpose) <> ''),
    applies_to uuid NOT NULL REFERENCES applicability(id),
    current_rev bigint,
    UNIQUE (asset_version_id, purpose, applies_to),
    UNIQUE (id, asset_version_id)
);

CREATE TABLE permit_decision (
    scope_id uuid NOT NULL REFERENCES permit_scope(id),
    rev bigint NOT NULL CHECK (rev > 0),
    prev_rev bigint,
    is_allowed boolean NOT NULL,
    valid_from timestamptz NOT NULL,
    valid_until timestamptz,
    person_id uuid NOT NULL REFERENCES person(id),
    reason_ref uuid NOT NULL REFERENCES evidence(id),
    recorded_at timestamptz NOT NULL,
    PRIMARY KEY (scope_id, rev),
    FOREIGN KEY (scope_id, prev_rev) REFERENCES permit_decision(scope_id, rev),
    CHECK ((rev = 1 AND prev_rev IS NULL)
        OR (rev > 1 AND prev_rev IS NOT NULL AND prev_rev = rev - 1)),
    CHECK (valid_until IS NULL OR valid_from < valid_until)
);

CREATE TABLE suspension (
    id uuid PRIMARY KEY,
    scope_id uuid NOT NULL, rev bigint NOT NULL,
    scan_ref uuid NOT NULL REFERENCES evidence(id),
    UNIQUE (scope_id, rev),
    FOREIGN KEY (scope_id, rev) REFERENCES permit_decision(scope_id, rev)
);

ALTER TABLE permit_scope ADD CONSTRAINT fk_current_permit
    FOREIGN KEY (id, current_rev) REFERENCES permit_decision(scope_id, rev);
