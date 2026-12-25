"""Transaction-bound evidence for converting persisted authorization decisions."""

from collections.abc import Iterator
from contextlib import contextmanager
from importlib import import_module
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import Connection


def input_evidence_installed(connection: Connection) -> bool:
    return bool(
        connection.scalar(
            text("SELECT to_regprocedure('lodge_private.require_policy_conversion()')")
        )
    )


def install_input_evidence_functions(connection: Connection) -> None:
    """Private tables and functions only; touches no busy content table."""
    connection.execute(
        text((Path(__file__).parent / "sql" / "0705_policy_input_evidence.sql").read_text())
    )


def input_evidence_trigger_steps() -> list[str]:
    """Idempotent per-table steps; each replaces its trigger without a gap."""
    assets = import_module("backend.migrations.versions.0688_logical_asset_access")._ASSETS
    steps = []
    for kind, table in (*assets.items(), ("asset_edge", "asset_edges")):
        columns = "id" if kind == "asset_edge" else "id,project_id"
        steps.append(
            f"DROP TRIGGER IF EXISTS lodge_forget_input_identity ON {table};\n"
            f"CREATE TRIGGER lodge_forget_input_identity AFTER DELETE OR UPDATE OF {columns} "
            f"ON {table} FOR EACH ROW EXECUTE FUNCTION "
            f"lodge_private.forget_access_input_identity('{kind}')"
        )
    return steps


def install_input_evidence(connection: Connection) -> None:
    install_input_evidence_functions(connection)
    for step in input_evidence_trigger_steps():
        connection.execute(text(step))


@contextmanager
def conversion_context(connection: Connection, revision: str) -> Iterator[None]:
    """Leave no reusable migration authority, even when conversion raises."""
    if revision not in {"0705", "0706"}:
        raise ValueError("Only persisted subject and property policy conversions are supported")
    if connection.scalar(
        text("SELECT to_regprocedure('lodge_private.policy_conversion_context()')")
    ):
        raise RuntimeError("A policy conversion is already active")
    with connection.begin_nested():
        transaction = str(connection.scalar(text("SELECT pg_current_xact_id()")))
        if not transaction.isdecimal():
            raise RuntimeError("A policy conversion requires an assigned transaction")
        connection.execute(
            text(
                "CREATE FUNCTION lodge_private.policy_conversion_context() RETURNS jsonb "
                "LANGUAGE sql STABLE SECURITY INVOKER "
                "SET search_path=pg_catalog,public,pg_temp AS $context$ "
                f"SELECT jsonb_build_object('revision','{revision}',"
                f"'transaction','{transaction}') $context$"
            )
        )
        connection.execute(
            text("REVOKE ALL ON FUNCTION lodge_private.policy_conversion_context() FROM PUBLIC")
        )
        yield
        connection.execute(text("DROP FUNCTION lodge_private.policy_conversion_context()"))
