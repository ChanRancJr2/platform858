SET LOCAL search_path = p032_v1, pg_catalog, pg_temp;

INSERT INTO version_ref
SELECT id, :org, '04', kind, gen_random_uuid(), 1, :source, gen_random_uuid(), 'sim-' || kind, now()
FROM (VALUES (:parser, 'parser'), (:region, 'region'), (:body, 'text'),
             (:old_body, 'old_text')) v(id,kind);

INSERT INTO evidence (id, org_id, environment_ref, issuer, kind, object_ref, digest, recorded_at)
SELECT id, :org, :env, 'lab', kind, subject, 'sim-' || kind, now()
FROM (VALUES (:source_proof, 'source', :asset), (:reg, 'registration', :version),
             (:old_reg, 'registration', :old_version), (:why, 'permit_reason', :marketing),
             (:why_old, 'permit_reason', :archive), (:why_teach, 'permit_reason', :teaching),
             (:scan, 'suspension_scan', :marketing)) e(id,kind,subject);

INSERT INTO applicability VALUES (:audience, :org, 'course', gen_random_uuid());
INSERT INTO asset VALUES (:asset, :org, :source_proof);
INSERT INTO asset_version
    (id,asset_id,version_no,file_ref,digest,file_kind,page_count,registered_ref)
VALUES (:old_version,:asset,1,gen_random_uuid(),'sim-v1','pdf',9,:old_reg),
       (:version,:asset,2,gen_random_uuid(),'sim-v2','pdf',12,:reg);

INSERT INTO location (id,asset_version_id,loc_no,kind,page_no,region_ref)
VALUES (:old_page,:old_version,1,'page',3,:region), (:page,:version,1,'page',5,:region);
INSERT INTO chunk VALUES (:old_chunk,:old_version,:old_page,:parser,1,:old_body),
                         (:chunk,:version,:page,:parser,1,:body);
INSERT INTO permit_scope VALUES
    (:archive,:old_version,'teaching',:audience,NULL),
    (:teaching,:version,'teaching',:audience,NULL),
    (:marketing,:version,'admissions',:audience,NULL);
