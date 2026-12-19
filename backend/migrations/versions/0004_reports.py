"""Versioned report publication and isolated learning imports."""
from pathlib import Path

from alembic import context, op

revision = "0004"
down_revision = "0003"

TABLES = ('report_series', 'report_snapshot', 'snapshot_source', 'snapshot_gap', 'learning_batch')


def guard(expected):
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("SET LOCAL search_path = pg_catalog, pg_temp")
    op.execute("LOCK TABLE public.platform858_revision IN EXCLUSIVE MODE")
    op.execute(f"""
        DO $guard$
        BEGIN
            IF (SELECT count(*) FROM public.platform858_revision) <> 1
               OR NOT EXISTS (SELECT 1 FROM public.platform858_revision
                              WHERE version_num = '{expected}') THEN
                RAISE EXCEPTION 'unexpected migration revision';
            END IF;
        END
        $guard$
    """)


def upgrade():
    guard(down_revision)
    if context.get_x_argument() == ["restore=held"]:
        for table in TABLES:
            op.execute(f"ALTER TABLE p05_reports_held.{table} SET SCHEMA p032_v1")
        return

    op.execute("""
        DO $guard$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_class WHERE relnamespace = to_regnamespace('p05_reports_held')) THEN
                RAISE EXCEPTION 'held report tables exist, review recovery first';
            END IF;
        END
        $guard$
    """)
    op.execute("SET LOCAL search_path = p032_v1, pg_catalog, pg_temp")
    ddl = Path(__file__).with_suffix(".sql").read_text(encoding="utf-8")
    op.execute(ddl.rstrip().removesuffix(";"))


def downgrade():
    guard(revision)
    op.execute("CREATE SCHEMA IF NOT EXISTS p05_reports_held")
    for table in reversed(TABLES):
        op.execute(f"ALTER TABLE p032_v1.{table} SET SCHEMA p05_reports_held")
