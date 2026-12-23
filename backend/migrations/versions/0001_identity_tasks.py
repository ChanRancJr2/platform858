"""First isolated identity and task-claim experiment."""

from pathlib import Path

from alembic import context, op

revision = "0001"
down_revision = "0000"


def require_revision(expected: str):
    # The starting revision passed to an offline render is only a claim.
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
    require_revision(down_revision)
    if context.get_x_argument() == ["restore=held"]:
        op.execute("ALTER SCHEMA p032_v1_held RENAME TO p032_v1")
        return

    op.execute("""
        DO $guard$
        BEGIN
            IF pg_catalog.to_regnamespace('p032_v1_held') IS NOT NULL THEN
                RAISE EXCEPTION 'held schema exists, review recovery first';
            END IF;
        END
        $guard$
    """)
    op.execute("CREATE SCHEMA p032_v1")
    op.execute("SET LOCAL search_path = p032_v1, pg_catalog, pg_temp")
    ddl = Path(__file__).with_suffix(".sql").read_text(encoding="utf-8")
    op.execute(ddl.rstrip().removesuffix(";"))


def downgrade():
    require_revision(revision)
    op.execute("ALTER SCHEMA p032_v1 RENAME TO p032_v1_held")
