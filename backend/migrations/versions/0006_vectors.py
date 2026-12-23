"""Versioned lexical features and exact pgvector search."""
from pathlib import Path

from alembic import context, op

revision = "0006"
down_revision = "0005"

TABLES = ("index_release", "member_feature")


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
    op.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
    op.execute("""
        DO $guard$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_extension WHERE extname='vector'
                           AND extnamespace='public'::regnamespace AND extversion='1.0.0') THEN
                RAISE EXCEPTION 'expected public.vector 1.0.0';
            END IF;
        END
        $guard$
    """)
    if context.get_x_argument() == ["restore=held"]:
        for table in TABLES:
            op.execute(f"ALTER TABLE p06_vector_held.{table} SET SCHEMA p032_v1")
        return

    op.execute("""
        DO $guard$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_class WHERE relnamespace = to_regnamespace('p06_vector_held')) THEN
                RAISE EXCEPTION 'held vector tables exist, review recovery first';
            END IF;
        END
        $guard$
    """)
    op.execute("SET LOCAL search_path = p032_v1, pg_catalog, pg_temp")
    ddl = Path(__file__).with_suffix(".sql").read_text(encoding="utf-8")
    op.execute(ddl.rstrip().removesuffix(";"))


def downgrade():
    guard(revision)
    op.execute("CREATE SCHEMA IF NOT EXISTS p06_vector_held")
    for table in reversed(TABLES):
        op.execute(f"ALTER TABLE p032_v1.{table} SET SCHEMA p06_vector_held")
