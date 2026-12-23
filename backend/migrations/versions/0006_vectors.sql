CREATE TABLE index_release (
    release_id uuid PRIMARY KEY,
    release_kind text NOT NULL CHECK (release_kind = 'retrieval_release'),
    encoder text NOT NULL CHECK (btrim(encoder) <> ''),
    dim integer NOT NULL CHECK (dim BETWEEN 1 AND 16000),
    member_count integer NOT NULL CHECK (member_count > 0),
    FOREIGN KEY (release_id, release_kind) REFERENCES version_ref(id, kind),
    UNIQUE (release_id, dim)
);
CREATE TABLE member_feature (
    release_id uuid NOT NULL, chunk_id uuid NOT NULL, dim integer NOT NULL,
    asset_version_id uuid NOT NULL, location_id uuid NOT NULL,
    source_digest text NOT NULL CHECK (length(source_digest) = 64),
    term_freq jsonb NOT NULL CHECK (jsonb_typeof(term_freq)='object' AND term_freq <> '{}'::jsonb),
    token_count integer NOT NULL CHECK (token_count > 0),
    embedding public.vector NOT NULL,
    PRIMARY KEY (release_id, chunk_id),
    FOREIGN KEY (release_id,dim) REFERENCES index_release(release_id,dim),
    FOREIGN KEY (chunk_id,asset_version_id,location_id)
        REFERENCES chunk(id,asset_version_id,location_id),
    CHECK (public.vector_dims(embedding)=dim AND public.vector_norm(embedding)>0)
);
