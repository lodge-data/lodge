"""Tests for the datatable + schema_snapshot @assets."""

from __future__ import annotations

import uuid
from types import MappingProxyType

import pytest
from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.schema_snapshots import DataTableSchemaSnapshot
from backend.modules.asset_graph import RunContext, get_asset
from backend.modules.asset_graph.assets.datatable import (
    DATATABLES_PARTITION_SPEC,
    DataTableAssetError,
    materialize_datatable,
    materialize_schema_snapshot,
    register_datatable_asset,
    register_schema_snapshot_asset,
)
from backend.modules.asset_graph.core.registry import _clear_registry
from backend.tests.support.owner_privileges import schema_owner

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _ensure_registered():
    _clear_registry()
    register_datatable_asset()
    register_schema_snapshot_asset()
    yield
    _clear_registry()


# ---------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------


def _make_table(
    db_session: Session,
    project: Project,
    *,
    pg_table_name: str | None = None,
    cached_columns: list[dict] | None = None,
) -> DataTable:
    """Create a DataTable row + an empty backing data_<...> table.

    The asset reads ``information_schema.columns`` against the
    backing table, so the test must materialize a real Postgres
    table that matches ``pg_table_name``. Caller-supplied
    ``cached_columns`` populate the model row but the live schema
    is what the asset will see.
    """
    pg_name = pg_table_name or f"data_{uuid.uuid4().hex[:8]}_probe"
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="probe",
        pg_table_name=pg_name,
        columns=cached_columns or [],
        row_count=0,
        source_filename="probe.csv",
        status="active",
    )
    db_session.add(table)
    db_session.commit()
    db_session.refresh(table)
    return table


def _create_backing(
    db_session: Session,
    pg_table_name: str,
    columns_sql: str,
    rows: list[tuple] | None = None,
) -> None:
    """Materialize the live data table the asset will introspect."""
    with schema_owner(db_session):
        db_session.execute(text(f'CREATE TABLE "{pg_table_name}" ({columns_sql})'))
    db_session.commit()
    if rows:
        # Insert some rows so SELECT COUNT(*) returns a non-zero
        # value the asset can write back.
        for row in rows:
            placeholders = ", ".join(f":v{i}" for i in range(len(row)))
            params = {f"v{i}": v for i, v in enumerate(row)}
            db_session.execute(
                text(f'INSERT INTO "{pg_table_name}" VALUES ({placeholders})'),
                params,
            )
        db_session.commit()


def _make_context(db_session: Session, partition_key: str | None) -> RunContext:
    return RunContext(
        session=db_session,
        upstream=MappingProxyType({}),
        now=__import__("datetime").datetime.now(__import__("datetime").timezone.utc),
        partition_key=partition_key,
    )


# ---------------------------------------------------------------------
# Test classes
# ---------------------------------------------------------------------


class TestRegistration:
    def test_datatable_registered_with_correct_metadata(self) -> None:
        defn = get_asset("datatable")
        assert defn.key == "datatable"
        assert defn.group == "ingestion"
        assert defn.partitions == DATATABLES_PARTITION_SPEC

    def test_schema_snapshot_registered_with_dep_on_datatable(self) -> None:
        defn = get_asset("schema_snapshot")
        assert defn.key == "schema_snapshot"
        assert defn.group == "ingestion"
        assert "datatable" in defn.deps
        assert defn.partitions == DATATABLES_PARTITION_SPEC


class TestMissingInputs:
    def test_datatable_missing_partition_key_raises(self, db_session: Session) -> None:
        with pytest.raises(DataTableAssetError):
            materialize_datatable(context=_make_context(db_session, None))

    def test_datatable_invalid_uuid_raises(self, db_session: Session) -> None:
        with pytest.raises(DataTableAssetError):
            materialize_datatable(context=_make_context(db_session, "not-a-uuid"))

    def test_datatable_missing_row_raises(self, db_session: Session) -> None:
        with pytest.raises(DataTableAssetError):
            materialize_datatable(context=_make_context(db_session, str(uuid.uuid4())))

    def test_datatable_invalid_pg_name_raises(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """A row whose pg_table_name fails the strict allowlist
        (e.g., set via direct SQL touch) must NOT be introspected.
        Pin the defense — interpolating an unsanitized
        pg_table_name into a SQL identifier was the historic
        attack surface this guard closes."""
        # Bypass the create-time allowlist by setting an unsafe
        # pg_table_name directly on the ORM row. The asset's
        # post-load validator must catch it before any
        # interpolation reaches SQL.
        table = _make_table(db_session, project)
        table.pg_table_name = "evil-table; DROP TABLE users;--"
        db_session.add(table)
        db_session.commit()
        with pytest.raises(DataTableAssetError):
            materialize_datatable(context=_make_context(db_session, str(table.id)))

    def test_invalid_pg_name_error_sanitizes_payload(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """Pin the error-string sanitizer: a pg_table_name with
        control chars (newline injection) gets truncated + non-
        printables stripped before reaching the error message.
        The 500-char runner cap on AssetRunResult.error is NOT a
        log-injection defense by itself — preview length must cap
        BEFORE the message even reaches the runner."""
        table = _make_table(db_session, project)
        # 100-char payload with embedded CR/LF — the column is
        # varchar(128) so this fits, but the asset's preview cap
        # (32 chars) must trim it well before that.
        table.pg_table_name = "evil\r\n" + "A" * 100
        db_session.add(table)
        db_session.commit()

        with pytest.raises(DataTableAssetError) as exc_info:
            materialize_datatable(context=_make_context(db_session, str(table.id)))

        msg = str(exc_info.value)
        # Sanitizer drops CR/LF + replaces non-printables.
        assert "\n" not in msg
        assert "\r" not in msg
        # Preview is capped at 32 chars + "..." → the full 100-char
        # "A" run must not appear.
        assert "A" * 50 not in msg


class TestDatatableRefresh:
    def test_writes_back_columns_and_row_count(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """Happy path: the asset reads information_schema for the
        live backing table, computes COUNT(*), and updates the
        DataTable row in the runner's session."""
        table = _make_table(db_session, project)
        _create_backing(
            db_session,
            table.pg_table_name,
            "id integer, name text",
            rows=[(1, "alice"), (2, "bob"), (3, "carol")],
        )

        result = materialize_datatable(context=_make_context(db_session, str(table.id)))

        assert result["datatable_id"] == str(table.id)
        assert result["row_count"] == 3
        assert result["columns_count"] == 2
        col_names = [c["name"] for c in result["columns"]]
        assert col_names == ["id", "name"]

        # Asset writes via session.add but doesn't commit (the
        # runner owns the outer commit). The ORM instance reflects
        # the in-session state; commit + re-query confirms the
        # changes will land when the runner commits.
        db_session.commit()
        fetched = db_session.get(DataTable, table.id)
        assert fetched is not None
        assert fetched.row_count == 3
        assert [c["name"] for c in (fetched.columns or [])] == ["id", "name"]

    def test_idempotent_on_stable_data(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """Two consecutive runs against unchanged data produce the
        same column list + row_count."""
        table = _make_table(db_session, project)
        _create_backing(
            db_session,
            table.pg_table_name,
            "id integer",
            rows=[(1,), (2,)],
        )
        ctx = _make_context(db_session, str(table.id))

        first = materialize_datatable(context=ctx)
        second = materialize_datatable(context=ctx)

        assert first == second


class TestSchemaSnapshot:
    def test_writes_snapshot_when_columns_changed(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """Schema snapshot lands when DataTable.columns differs
        from the latest stored snapshot. First call always lands."""
        table = _make_table(db_session, project, cached_columns=[{"name": "id", "type": "integer"}])
        _create_backing(db_session, table.pg_table_name, "id integer")

        # Run datatable first (refreshes columns), then snapshot.
        ctx = _make_context(db_session, str(table.id))
        materialize_datatable(context=ctx)
        result = materialize_schema_snapshot(context=ctx)

        assert result["snapshot_id"] is not None
        snapshots = list(
            db_session.execute(
                select(DataTableSchemaSnapshot).where(
                    col(DataTableSchemaSnapshot.datatable_id) == table.id
                )
            )
            .scalars()
            .all()
        )
        assert len(snapshots) == 1

    def test_no_op_when_columns_unchanged(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """Second snapshot is a no-op when the live columns
        haven't drifted from the last recorded snapshot."""
        table = _make_table(db_session, project)
        _create_backing(db_session, table.pg_table_name, "id integer")
        ctx = _make_context(db_session, str(table.id))

        materialize_datatable(context=ctx)
        first = materialize_schema_snapshot(context=ctx)
        # Re-run without touching the backing table.
        materialize_datatable(context=ctx)
        second = materialize_schema_snapshot(context=ctx)

        # First call records, second returns None for snapshot_id.
        assert first["snapshot_id"] is not None
        assert second["snapshot_id"] is None

    def test_drift_event_emitted_when_expected_diverges(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """If DataTable.expected_schema is set and diverges from the
        live schema, a domain event ``datatable.schema.drift`` is
        emitted. Confirms the wiring through to the
        emit_drift_event_if_drifted helper."""
        table = _make_table(db_session, project)
        # Pin an expected schema that won't match the live table.
        table.expected_schema = [
            {"name": "id", "type": "integer"},
            {"name": "name", "type": "text"},
        ]
        db_session.add(table)
        db_session.commit()
        _create_backing(db_session, table.pg_table_name, "id integer")  # missing 'name'

        ctx = _make_context(db_session, str(table.id))
        materialize_datatable(context=ctx)
        result = materialize_schema_snapshot(context=ctx)

        assert result["drifted"] is True
        events = list(
            db_session.execute(
                select(DomainEvent).where(col(DomainEvent.verb) == "datatable.schema.drift")
            )
            .scalars()
            .all()
        )
        assert len(events) >= 1

    def test_no_drift_when_expected_matches(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """Matching expected_schema → no drift event."""
        table = _make_table(db_session, project)
        table.expected_schema = [{"name": "id", "type": "integer"}]
        db_session.add(table)
        db_session.commit()
        _create_backing(db_session, table.pg_table_name, "id integer")

        ctx = _make_context(db_session, str(table.id))
        materialize_datatable(context=ctx)
        result = materialize_schema_snapshot(context=ctx)

        assert result["drifted"] is False
