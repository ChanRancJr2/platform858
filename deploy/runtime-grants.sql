-- Apply after migration and again after a no-ACL restore, as the disposable owner.
REVOKE ALL ON SCHEMA rehearsal, p032_v1 FROM PUBLIC;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON FUNCTION rehearsal.locked_gate() FROM PUBLIC;
GRANT USAGE ON SCHEMA p032_v1, rehearsal TO runtime_api, runtime_worker;
GRANT EXECUTE ON FUNCTION rehearsal.locked_gate() TO runtime_api, runtime_worker;
GRANT SELECT ON public.platform858_revision TO runtime_api, runtime_worker;
GRANT SELECT,INSERT,UPDATE ON ALL TABLES IN SCHEMA p032_v1 TO runtime_api;
-- Session issuance, delegation registration and recovery belong to the isolated controller.
REVOKE INSERT,UPDATE ON p032_v1.web_session,p032_v1.account,p032_v1.recovery_batch,
    p032_v1.task_grant,p032_v1.grant_identity,p032_v1.grant_revocation FROM runtime_api;
-- Row locks need at least one column with UPDATE privilege.
GRANT UPDATE(id) ON p032_v1.web_session, p032_v1.account,p032_v1.task_grant TO runtime_api;
GRANT SELECT ON rehearsal.probe, rehearsal.pulse TO runtime_worker;
GRANT UPDATE(seen,ticks) ON rehearsal.pulse TO runtime_worker;
GRANT SELECT ON p032_v1.task, p032_v1.task_step, p032_v1.attempt,
    p032_v1.identity_scope,p032_v1.identity_decision,p032_v1.grant_identity,
    p032_v1.task_grant,p032_v1.grant_revocation,p032_v1.evidence,p032_v1.recovery_batch,
    p032_v1.account TO runtime_worker;
GRANT UPDATE(id) ON p032_v1.identity_scope,p032_v1.task_grant,p032_v1.task_step TO runtime_worker;
GRANT UPDATE(status,revision) ON p032_v1.task TO runtime_worker;
GRANT INSERT,UPDATE(can_write) ON p032_v1.attempt TO runtime_worker;
