"""The migration test uses a fresh database, never an existing business database."""
import os
from uuid import uuid4

import psycopg
from psycopg import sql
import pytest

from academy.migrate import config, migrate, open_db, revision
from academy.settings import Settings
from alembic import command


def test_new_identity_plan(monkeypatch):
    monkeypatch.setenv("APP858_ENV","test")
    cfg=config()
    command.upgrade(cfg,"0012:0013",sql=True)
    plan=cfg.output_buffer.getvalue()
    assert "WHEN '02' THEN 'content'" in plan and "false AS released" in plan
    assert "UPDATE p032_v1" not in plan and "DROP " not in plan


@pytest.mark.skipif(os.environ.get("ACADEMY_TEST_DB")!="disposable", reason="requires local 858 Compose")
def test_preserve_legacy_ownership(monkeypatch):
    monkeypatch.setenv("APP858_ENV","test")
    settings=Settings.read()
    name="trial_"+uuid4().hex
    ref=sql.Identifier(name)
    with open_db(settings) as base:
        base.execute(sql.SQL("CREATE DATABASE {}").format(ref))
        try:
            with open_db(settings,name) as c:
                assert migrate(c,"0012")=="0012"
                org,asset,group=uuid4(),uuid4(),uuid4()
                for owner in ("01","02","unknown"):
                    c.execute("""INSERT INTO p032_v1.version_ref(id,org_id,owner_module,kind,object_id,
                        revision,source_group,content_ref,digest,recorded_at)
                        VALUES (gen_random_uuid(),%s,%s,'clip',%s,1,%s,gen_random_uuid(),%s,now())""",
                        (org,owner,asset,group,"hash-"+owner))
                assert migrate(c,"0013")=="0013"
                assert migrate(c,"0013")=="0013"
                expected=[("01","content",False),("02","content",False),("unknown",None,False)]
                q="SELECT previous_owner,collection,released FROM academy.historical_owner ORDER BY 1"
                assert c.execute(q).fetchall()==expected
                assert c.execute("SELECT slug FROM academy.module WHERE ordinal=2").fetchone()==("admissions",)
                c.execute("INSERT INTO academy.account VALUES ('student','同学','student')")
                assert migrate(c,"0012",rollback=True)=="0012"
                assert c.execute("SELECT count(*) FROM p032_v1.version_ref").fetchone()==(3,)
                with pytest.raises(psycopg.errors.RaiseException,match="held workspace"):
                    migrate(c,"0013")
                assert revision(c)=="0012"
                assert migrate(c,"0013",restore=True)=="0013"
                assert c.execute(q).fetchall()==expected
                assert c.execute("SELECT id FROM academy.account").fetchone()==("student",)
        finally:
            base.execute(sql.SQL("DROP DATABASE {}").format(ref))
