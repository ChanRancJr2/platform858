"""Apply reviewed Alembic plans exclusively to this local 858 stack."""
from __future__ import annotations

import argparse
import io
import os

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
import psycopg

from .settings import Settings, ROOT


def config(restore: bool = False):
    return Config(ROOT / "backend" / "alembic.ini", output_buffer=io.StringIO(),
                  cmd_opts=argparse.Namespace(x=["restore=held"] if restore else []))


def open_db(settings: Settings, database: str = "course858"):
    return psycopg.connect(host="127.0.0.1", port=settings.db_port, user="academy",
                            password=settings.password, dbname=database, connect_timeout=4,
                            autocommit=True)


def revision(c) -> str | None:
    if c.execute("SELECT to_regclass('public.platform858_revision')").fetchone()[0] is None:
        return None
    versions = c.execute("SELECT version_num FROM public.platform858_revision").fetchall()
    if len(versions) != 1:
        raise RuntimeError("版本记录异常，禁止自动迁移")
    return versions[0][0]


def migrate(c, target: str = "head", *, restore: bool = False, rollback: bool = False) -> str:
    os.environ.setdefault("APP858_ENV","local")
    cfg = config(restore)
    script = ScriptDirectory.from_config(cfg)
    destination = script.get_revision(target).revision
    if not c.execute("SELECT pg_try_advisory_lock(858, 1301)").fetchone()[0]:
        raise RuntimeError("迁移正在进行")
    try:
        before = revision(c)
        if before == destination:
            return destination
        if before is None:
            found = c.execute("""SELECT count(*) FROM pg_namespace
                WHERE nspname IN ('p032_v1','academy','academy_held')""").fetchone()[0]
            if found or restore or rollback:
                raise RuntimeError("已有数据缺少版本记录，请核对数据来源")
        if rollback:
            if restore or not before or script.get_revision(before).down_revision != destination:
                raise ValueError("仅支持单版本回退")
            command.downgrade(cfg, f"{before}:{destination}", sql=True)
        else:
            command.upgrade(cfg, f"{before}:{destination}" if before else destination, sql=True)
        sql = cfg.output_buffer.getvalue()
        if not sql.strip().startswith("BEGIN;") or not sql.strip().endswith("COMMIT;"):
            raise RuntimeError("迁移事务缺失")
        try:
            c.execute(sql, prepare=False)
        except Exception:
            c.execute("ROLLBACK")
            raise
        if revision(c) != destination:
            raise RuntimeError("迁移版本不匹配")
        return destination
    finally:
        c.execute("SELECT pg_advisory_unlock(858, 1301)")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--to",default="head")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--restore",action="store_true")
    group.add_argument("--rollback",action="store_true")
    args = parser.parse_args()
    with open_db(Settings.read()) as c:
        print("数据库版本",migrate(c,args.to,restore=args.restore,rollback=args.rollback))


if __name__ == "__main__":
    main()
