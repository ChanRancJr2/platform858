"""Add stable business identities without rewriting historical version owners."""
from pathlib import Path

from alembic import context, op

revision = "0013"
down_revision = "0012"


def lock(expected):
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
    lock(down_revision)
    if context.get_x_argument() == ["restore=held"]:
        op.execute("ALTER SCHEMA academy_held RENAME TO academy")
        return
    op.execute("""
        DO $guard$
        BEGIN
            IF to_regnamespace('academy_held') IS NOT NULL THEN
                RAISE EXCEPTION 'held workspace exists; restore it before continuing';
            END IF;
        END
        $guard$
    """)
    op.execute("CREATE SCHEMA academy")
    op.execute("SET LOCAL search_path = academy, pg_catalog, public, pg_temp")
    op.execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8").rstrip().removesuffix(";"))


def downgrade():
    lock(revision)
    op.execute("ALTER SCHEMA academy RENAME TO academy_held")
