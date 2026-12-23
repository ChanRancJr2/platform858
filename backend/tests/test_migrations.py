import io
from argparse import Namespace
from pathlib import Path

from alembic import command
from alembic.config import Config
from pglast import ast, parse_plpgsql, parse_sql
from pglast.enums import ConstrType
from pglast.stream import RawStream
import pytest


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setenv("APP858_ENV", "test")
    monkeypatch.delenv("DATABASE_URL", raising=False)


def config(*options):
    return Config(
        Path(__file__).resolve().parents[1] / "alembic.ini",
        output_buffer=io.StringIO(),
        cmd_opts=Namespace(x=list(options)),
    )


def render(direction, revisions, *options):
    cfg = config(*options)
    direction(cfg, revisions, sql=True)
    sql = cfg.output_buffer.getvalue()
    assert sql.strip().startswith("BEGIN;")
    assert sql.strip().endswith("COMMIT;")
    assert "DROP " not in sql and "CASCADE" not in sql
    statements = [node.stmt for node in parse_sql(sql)]
    for statement in statements:
        if isinstance(statement, ast.DoStmt):
            assert parse_plpgsql(RawStream()(statement))
    return sql, statements


def test_online_execution_is_disabled():
    with pytest.raises(RuntimeError, match="offline"):
        command.upgrade(config(), "head")


@pytest.mark.parametrize("variable,value", [
    ("APP858_ENV", "prod"), ("APP858_ENV", ""), ("DATABASE_URL", "private-value"),
])
def test_reject_misconfiguration(monkeypatch, variable, value):
    monkeypatch.setenv(variable, value)
    with pytest.raises(RuntimeError, match=variable) as error:
        render(command.upgrade, "0002")
    assert "private-value" not in str(error.value)


def test_empty_database_preview():
    sql, statements = render(command.upgrade, "0002")
    assert sql.index("LOCK TABLE public.platform858_revision") < sql.index("WHERE version_num = '0000'")
    assert "SET LOCAL search_path = p032_v1, pg_catalog, pg_temp;" in sql
    tables = [s.relation.relname for s in statements if isinstance(s, ast.CreateStmt)]
    assert tables[0] == "platform858_revision"
    assert tables[1:] == (
        "version_ref person scope_object evidence account web_session identity_scope "
        "identity_decision operation audit_record recovery_batch input_version task_grant "
        "task task_step attempt operation_task grant_identity grant_revocation "
        "applicability asset asset_version location chunk permit_scope permit_decision suspension"
    ).split()
    assert sql.index("to_regnamespace('p032_v1_held')") < sql.index("CREATE SCHEMA p032_v1;")
    assert sql.count("fk_live_identity") == 1
    assert sql.index("CREATE TABLE identity_decision") < sql.index("fk_live_identity")


def test_quarantine_restore_and_refuse_destructive_downgrade():
    down, _ = render(command.downgrade, "0001:0000")
    assert down.index("WHERE version_num = '0001'") < down.index("ALTER SCHEMA")
    assert "ALTER SCHEMA p032_v1 RENAME TO p032_v1_held;" in down
    restore, stmts = render(command.upgrade, "0000:0001", "restore=held")
    assert restore.index("WHERE version_num = '0000'") < restore.index("ALTER SCHEMA")
    assert "ALTER SCHEMA p032_v1_held RENAME TO p032_v1;" in restore
    assert not any(isinstance(stmt, ast.CreateStmt) for stmt in stmts)
    with pytest.raises(RuntimeError, match="0000"):
        command.downgrade(config(), "0001:base", sql=True)
    with pytest.raises(RuntimeError, match="restore"):
        command.upgrade(config("restore=typo"), "0000:0001", sql=True)
    with pytest.raises(RuntimeError, match="restore"):
        command.upgrade(config("restore=held"), "head", sql=True)


def check_dependencies(statements, expected=50):
    """Check only the column and key forms used by this PostgreSQL revision."""
    types, unique = {}, {}
    foreign_keys = 0
    for stmt in statements:
        if isinstance(stmt, ast.CreateStmt):
            name = stmt.relation.relname
            types[name] = {
                col.colname: RawStream()(col.typeName)
                for col in stmt.tableElts if isinstance(col, ast.ColumnDef)
            }
            unique[name] = set()
            constraints = []
            for col in stmt.tableElts:
                if isinstance(col, ast.ColumnDef):
                    constraints.extend((c, (col.colname,)) for c in col.constraints or ())
                else:
                    constraints.append((col, ()))
        elif isinstance(stmt, ast.AlterTableStmt):
            name = stmt.relation.relname
            constraints = [(cmd.def_, ()) for cmd in stmt.cmds]
        else:
            continue

        for constraint, inline in constraints:
            if constraint.contype in (ConstrType.CONSTR_PRIMARY, ConstrType.CONSTR_UNIQUE):
                key = inline or tuple(k.sval for k in constraint.keys)
                assert set(key) <= types[name].keys()
                unique[name].add(key)
        for constraint, inline in constraints:
            if constraint.contype != ConstrType.CONSTR_FOREIGN:
                continue
            foreign_keys += 1
            parent = constraint.pktable.relname
            local = inline or tuple(k.sval for k in constraint.fk_attrs)
            target = tuple(k.sval for k in constraint.pk_attrs)
            assert parent in unique, f"{name} references missing parent {parent}"
            assert target in unique[parent], f"{parent}{target} lacks a unique key"
            assert [types[name][k] for k in local] == [types[parent][k] for k in target]
    assert foreign_keys == expected


def test_dependencies_and_broken_parent():
    sql, statements = render(command.upgrade, "0002")
    check_dependencies(statements)
    broken = sql.replace("REFERENCES task_step(id)", "REFERENCES absent_step(id)")
    with pytest.raises(AssertionError, match="missing parent absent_step"):
        check_dependencies([node.stmt for node in parse_sql(broken)])
    wrong = sql.replace("REFERENCES person(org_id, id)", "REFERENCES person(org_id, identity_ref)")
    with pytest.raises(AssertionError, match="lacks a unique key"):
        check_dependencies([node.stmt for node in parse_sql(wrong)])


def test_permit_preserving_downgrade():
    down, _ = render(command.downgrade, "0002:0001")
    restore, _ = render(command.upgrade, "0001:0002", "restore=held")
    for name in "applicability asset asset_version location chunk permit_scope permit_decision suspension".split():
        assert f"ALTER TABLE p032_v1.{name} SET SCHEMA p05_held" in down
        assert f"ALTER TABLE p05_held.{name} SET SCHEMA p032_v1" in restore
    with pytest.raises(RuntimeError, match="restore"):
        render(command.upgrade, "0000:0002", "restore=held")


def test_index_contracts():
    _, statements = render(command.upgrade, "0002")
    indexes = [stmt for stmt in statements if isinstance(stmt, ast.IndexStmt)]
    assert len(indexes) == 6
    assert {
        idx.idxname: (
            idx.relation.relname, idx.unique, tuple(col.name for col in idx.indexParams),
            RawStream()(idx.whereClause) if idx.whereClause else None,
        )
        for idx in indexes
    } == {
        "ux_attempt_writer": ("attempt", True, ("step_id",), "can_write"),
        "ix_live_sessions": ("web_session", False, ("account_id", "idle_until"), "revoked_at IS NULL"),
        "ix_task_ready": ("task", False, ("ready_at", "id"), "status = 'queued'"),
        "uq_account_or_role": (
            "identity_scope", True, ("account_id", "kind", "scope_key"), "account_id IS NOT NULL",
        ),
        "uq_person_group": ("identity_scope", True, ("scope_key", "person_id"), "kind = 'member'"),
        "ix_grant_identity_impact": (
            "grant_identity", False, ("scope_id", "base_rev", "grant_id"), None,
        ),
    }


def test_impact_schema():
    up, stmts = render(command.upgrade, "0003")
    check_dependencies(stmts, expected=122)
    assert "fk_non_delivery" in up and "ix_use_scope" in up
    down, _ = render(command.downgrade, "0003:0002")
    restore, _ = render(command.upgrade, "0002:0003", "restore=held")
    assert down.count("SET SCHEMA p05_impact_held") == 23
    assert restore.count("SET SCHEMA p032_v1") == 23


def test_reporting_schema():
    up, stmts = render(command.upgrade, "0004")
    check_dependencies(stmts, expected=137)
    assert "fk_series_rule" in up
    down, _ = render(command.downgrade, "0004:0003")
    restore, _ = render(command.upgrade, "0003:0004", "restore=held")
    assert down.count("SET SCHEMA p05_reports_held") == 5
    assert restore.count("SET SCHEMA p032_v1") == 5


def test_authorized_retrieval_schema():
    _, stmts = render(command.upgrade, "0005")
    check_dependencies(stmts, expected=149)
    down, _ = render(command.downgrade, "0005:0004")
    restore, _ = render(command.upgrade, "0004:0005", "restore=held")
    assert down.count("SET SCHEMA p06_search_held") == 5
    assert restore.count("SET SCHEMA p032_v1") == 5


def test_pgvector_schema():
    up, stmts = render(command.upgrade, "0006")
    check_dependencies(stmts, expected=152)
    assert "public.vector_norm" in up
    down, _ = render(command.downgrade, "0006:0005")
    restore, _ = render(command.upgrade, "0005:0006", "restore=held")
    assert down.count("SET SCHEMA p06_vector_held") == 2
    assert restore.count("SET SCHEMA p032_v1") == 2


def test_call_schema():
    up, stmts = render(command.upgrade, "0007")
    check_dependencies(stmts, expected=169)
    assert "ux_one_outcome" in up
    down, _ = render(command.downgrade, "0007:0006")
    restore, _ = render(command.upgrade, "0006:0007", "restore=held")
    assert down.count("SET SCHEMA p06_calls_held") == 11
    assert restore.count("SET SCHEMA p032_v1") == 11


def test_campaign_schema():
    _, stmts = render(command.upgrade, "0008")
    check_dependencies(stmts, expected=214)
    down, _ = render(command.downgrade, "0008:0007")
    restore, _ = render(command.upgrade, "0007:0008", "restore=held")
    assert down.count("SET SCHEMA p07_campaign_held") == 14
    assert restore.count("SET SCHEMA p032_v1") == 14


def test_desk_schema():
    _, stmts = render(command.upgrade, "0009")
    check_dependencies(stmts, expected=219)
    down, _ = render(command.downgrade, "0009:0008")
    restore, _ = render(command.upgrade, "0008:0009", "restore=held")
    assert down.count("SET SCHEMA p07_desk_held") == 2
    assert restore.count("SET SCHEMA p032_v1") == 2


def test_sourcing_schema():
    _, stmts = render(command.upgrade, "0010")
    check_dependencies(stmts, expected=232)
    down, _ = render(command.downgrade, "0010:0009")
    restore, _ = render(command.upgrade, "0009:0010", "restore=held")
    assert down.count("SET SCHEMA p07_sourcing_held") == 4
    assert restore.count("SET SCHEMA p032_v1") == 4


def test_evaluation_schema():
    _, stmts = render(command.upgrade, "0011")
    check_dependencies(stmts, expected=253)
    down, _ = render(command.downgrade, "0011:0010")
    restore, _ = render(command.upgrade, "0010:0011", "restore=held")
    assert down.count("SET SCHEMA p07_evaluation_held") == 5
    assert restore.count("SET SCHEMA p032_v1") == 5


def test_teaching_schema():
    # The dependency count belongs to the historic teaching checkpoint.
    _, stmts = render(command.upgrade, "0012")
    check_dependencies(stmts, expected=314)
    down, _ = render(command.downgrade, "0012:0011")
    restore, _ = render(command.upgrade, "0011:0012", "restore=held")
    assert down.count("SET SCHEMA p07_teaching_held") == 18
    assert restore.count("SET SCHEMA p032_v1") == 18
