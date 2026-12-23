"""Hold and restore the teaching records as a unit."""

from pathlib import Path

from alembic import context, op

revision = "0012"
down_revision = "0011"

TABLES = (
    "receiver_event",
    "receiver_effect",
    "duty_receipt",
    "candidate_version",
    "exam",
    "exam_member",
    "exam_control",
    "paper_receipt",
    "rubric_point",
    "point_decision",
    "grade_sign",
    "grade_item",
    "appeal",
    "answer_segment",
    "answer_correction",
    "practice_item",
    "practice_event",
    "practice_decision",
)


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
            op.execute(f"ALTER TABLE p07_teaching_held.{table} SET SCHEMA p032_v1")
        return

    op.execute("""
        DO $guard$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_class WHERE relnamespace = to_regnamespace('p07_teaching_held')) THEN
                RAISE EXCEPTION 'held teaching tables exist, review recovery first';
            END IF;
        END
        $guard$
    """)
    op.execute("SET LOCAL search_path = p032_v1, pg_catalog, pg_temp")
    ddl = Path(__file__).with_suffix(".sql").read_text(encoding="utf-8")
    op.execute(ddl.rstrip().removesuffix(";"))


def downgrade():
    guard(revision)
    op.execute("CREATE SCHEMA IF NOT EXISTS p07_teaching_held")
    for table in reversed(TABLES):
        op.execute(f"ALTER TABLE p032_v1.{table} SET SCHEMA p07_teaching_held")
