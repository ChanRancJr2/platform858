INSERT INTO p032_v1.version_ref
    (id, org_id, owner_module, kind, object_id, revision, source_group, content_ref, digest, recorded_at)
SELECT id, :org, '04', kind, gen_random_uuid(), 1, :source, gen_random_uuid(), 'sim-' || kind, now()
FROM (VALUES (:env, 'environment'), (:inventory, 'inventory'), (:ceiling, 'ceiling')) v(id,kind);

INSERT INTO p032_v1.person VALUES (:person, :org, gen_random_uuid());
INSERT INTO p032_v1.account VALUES (:account, :org, :person, 1);
INSERT INTO p032_v1.web_session VALUES
    (:session, :account, :digest, 1, now(), now()+interval '1 hour', now()+interval '1 day', NULL);

INSERT INTO p032_v1.evidence
    (id, org_id, environment_ref, issuer, kind, object_ref, digest, recorded_at)
SELECT id, :org, :env, 'lab', kind, subject, 'sim-' || kind, now()
FROM (VALUES (:issued_ref, 'delegation', :grant), (:permission, 'approval', :person),
             (:proof, 'recovery', :recovery), (:receipt, 'acceptance', :task)) e(id,kind,subject);

INSERT INTO p032_v1.identity_scope (id, kind, person_id, account_id, scope_key) VALUES
    (:account_scope, 'account', :person, :account, :account),
    (:role, 'role', :person, :account, :role_key),
    (:member, 'member', :person, NULL, :group_key);
INSERT INTO p032_v1.identity_decision
    (scope_id, rev, allowed, valid_from, actor_id, basis_ref, recorded_at)
SELECT id, 1, true, now(), :person, :permission, now()
FROM p032_v1.identity_scope WHERE person_id = :person;
UPDATE p032_v1.identity_scope SET current_rev=1 WHERE person_id=:person;

INSERT INTO p032_v1.operation VALUES (:operation, :org, :person, 'key', 'input', :receipt);
INSERT INTO p032_v1.audit_record VALUES (:audit, :person, 'accept', :task, :receipt, now());
INSERT INTO p032_v1.recovery_batch VALUES (:recovery, :env, :proof, now());
INSERT INTO p032_v1.input_version VALUES (:input_id, :person, 1, :inventory);
INSERT INTO p032_v1.task_grant VALUES
    (:grant, :input_id, :account, :person, 'verify_input', 'rehearsal', :ceiling, :issued_ref);
INSERT INTO p032_v1.task VALUES
    (:task, '04', :input_id, :grant, NULL, 'queued', 1, now());
INSERT INTO p032_v1.task_step VALUES (:step, :task, 'verify_input');
INSERT INTO p032_v1.operation_task VALUES (:operation, :task, 'accepted');
INSERT INTO p032_v1.grant_identity
SELECT :grant, :account, :person, id, kind, account_id, 1
FROM p032_v1.identity_scope WHERE person_id=:person;
