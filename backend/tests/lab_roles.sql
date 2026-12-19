-- Experiment-only roles. The application never receives the administrator URL.
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON SCHEMA p032_v1 FROM PUBLIC;
GRANT USAGE ON SCHEMA p032_v1 TO lab_auth, lab_view, lab_worker;
SET LOCAL search_path = p032_v1, pg_catalog, pg_temp;

GRANT SELECT ON account, identity_scope, identity_decision TO lab_auth, lab_view, lab_worker;
GRANT SELECT ON web_session TO lab_auth, lab_view;
GRANT INSERT ON web_session, evidence, audit_record TO lab_auth;
GRANT UPDATE (idle_until, revoked_at) ON web_session TO lab_auth;
GRANT SELECT ON task, task_step, task_grant, recovery_batch, grant_revocation,
    evidence, grant_identity TO lab_view, lab_worker;
GRANT SELECT ON input_version TO lab_view;
GRANT SELECT, INSERT ON attempt TO lab_worker;
GRANT UPDATE (can_write) ON attempt TO lab_worker;
GRANT UPDATE (status, revision) ON task TO lab_worker;

-- PostgreSQL locking reads require an UPDATE privilege. Allow the id column
-- for locks only. Reject all actual updates of this immutable column.
CREATE FUNCTION prevent_id_update() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'immutable id' USING ERRCODE='42501';
END
$$;
DO $$
DECLARE tab text;
BEGIN
    FOREACH tab IN ARRAY ARRAY['account','identity_scope','web_session','task_grant','task','task_step']
    LOOP
        EXECUTE format('CREATE TRIGGER immutable_id BEFORE UPDATE OF id ON p032_v1.%I
                        FOR EACH STATEMENT EXECUTE FUNCTION p032_v1.prevent_id_update()', tab);
    END LOOP;
END
$$;
GRANT UPDATE (id) ON account TO lab_auth, lab_view;
GRANT UPDATE (id) ON identity_scope TO lab_auth, lab_view, lab_worker;
GRANT UPDATE (id) ON web_session, task TO lab_view;
GRANT UPDATE (id) ON task_grant, task_step TO lab_view, lab_worker;
