"""Keep the revision ledger outside the quarantinable business schema."""

revision = "0000"
down_revision = None


def upgrade():
    # Alembic creates the revision table when starting from an empty database.
    pass


def downgrade():
    raise RuntimeError("stop at 0000 to retain the migration ledger")
