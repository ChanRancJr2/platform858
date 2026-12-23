"""Only render PostgreSQL migration plans. No URL, engine or driver required."""
import os

from alembic import context


if not context.is_offline_mode():
    raise RuntimeError("offline previews only: pass --sql")
if os.getenv("APP858_ENV") not in {"local", "test"}:
    raise RuntimeError("APP858_ENV must be local or test")
if os.getenv("DATABASE_URL") or context.config.get_main_option("sqlalchemy.url"):
    raise RuntimeError("DATABASE_URL and connection settings are not accepted")

options = context.get_x_argument()
if options and options != ["restore=held"]:
    raise RuntimeError("only -x restore=held is supported")
context.configure(
    dialect_name="postgresql",
    version_table="platform858_revision",
    version_table_schema="public",
    literal_binds=True,
)
if options and (context.get_starting_revision_argument(), context.get_revision_argument()) not in {
    ("0000", "0001"), ("0001", "0002"), ("0002", "0003"), ("0003", "0004"), ("0004", "0005"),
    ("0005", "0006"), ("0006", "0007"), ("0007", "0008"), ("0008", "0009"),
    ("0009", "0010"), ("0010", "0011"), ("0011", "0012"), ("0012", "0013"),
    ("0013", "0014")
}:
    raise RuntimeError("restore requires one explicit forward revision")

with context.begin_transaction():
    context.run_migrations()
