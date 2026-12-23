"""Connect publication, inquiries, grades and study plans with explicit version IDs."""
from pathlib import Path
from alembic import op, context

revision="0014"
down_revision="0013"

TABLES = ("source","chunk","offering","intake","conversation_case","project","work","edition",
          "thread","inbound","outbound","booking","payment","roster","event","question","paper",
          "submission","grade","practice","attempt","memory","report","experiment")


def check(expected):
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("SET LOCAL search_path = academy, pg_catalog, public, pg_temp")
    op.execute("LOCK TABLE public.platform858_revision IN EXCLUSIVE MODE")
    op.execute(f"""DO $guard$ BEGIN
        IF (SELECT count(*) FROM public.platform858_revision) <> 1 OR
           NOT EXISTS(SELECT 1 FROM public.platform858_revision WHERE version_num='{expected}') THEN
           RAISE EXCEPTION 'unexpected course schema revision';
        END IF;
        END $guard$""")


def upgrade():
    check(down_revision)
    if context.get_x_argument()==["restore=held"]:
        for name in TABLES:
            op.execute(f"ALTER TABLE course_held.{name} SET SCHEMA academy")
        return
    op.execute("""DO $guard$ BEGIN
        IF to_regclass('course_held.source') IS NOT NULL THEN
            RAISE EXCEPTION 'held course data exists';
        END IF;
        END $guard$""")
    op.execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8").rstrip().removesuffix(";"))


def downgrade():
    check(revision)
    op.execute("CREATE SCHEMA IF NOT EXISTS course_held")
    for name in reversed(TABLES):
        op.execute(f"ALTER TABLE academy.{name} SET SCHEMA course_held")
