"""Tests for the network_mapping @asset."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from io import BytesIO
from types import MappingProxyType

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.models.assets.materializations import AssetMaterialization
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.files import DataTableFile
from backend.models.tables.transactions import DataTableTransaction
from backend.models.workspaces.network_mappings import NetworkMapping
from backend.modules.asset_graph import RunContext, get_asset
from backend.modules.asset_graph.assets.network_mapping import (
    NETWORK_MAPPINGS_PARTITION_SPEC,
    NetworkMappingError,
    materialize_network_mapping,
    register_network_mapping_asset,
)
from backend.modules.asset_graph.core.dynamic_partitions import has_partition_key
from backend.modules.asset_graph.core.registry import _clear_registry
from backend.modules.assets.types import AssetKind
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.tests.support.owner_privileges import schema_owner

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _ensure_registered():
    _clear_registry()
    register_network_mapping_asset()
    yield
    _clear_registry()


@pytest.fixture(autouse=True)
def _local_table_storage(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    storage = LocalFilesystemBackend(tmp_path / "table-storage")
    monkeypatch.setattr("backend.core.tables.storage.parquet._get_backend", lambda: storage)


# ---------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------


def _make_table(
    db_session: Session,
    project: Project,
    *,
    columns: list[dict],
    pg_table_name: str | None = None,
) -> DataTable:
    pg_name = pg_table_name or f"data_{uuid.uuid4().hex[:8]}_probe"
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="probe",
        pg_table_name=pg_name,
        columns=columns,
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
        for row in rows:
            placeholders = ", ".join(f":v{i}" for i in range(len(row)))
            params = {f"v{i}": v for i, v in enumerate(row)}
            db_session.execute(
                text(f'INSERT INTO "{pg_table_name}" VALUES ({placeholders})'),
                params,
            )
        db_session.commit()
    table = db_session.exec(select(DataTable).where(DataTable.pg_table_name == pg_table_name)).one()
    fields = [
        pa.field(name.strip(), pa.int64() if sql_type.strip() == "integer" else pa.string())
        for name, sql_type in (column.split() for column in columns_sql.split(","))
    ]
    result = db_session.execute(text(f'SELECT * FROM "{pg_table_name}"')).mappings().all()
    buffer = BytesIO()
    pq.write_table(
        pa.Table.from_pylist([dict(row) for row in result], schema=pa.schema(fields)), buffer
    )
    key = f"network-mapping-tests/{table.id}.parquet"
    from backend.core.tables.storage.parquet import _get_backend

    _get_backend().put(key, buffer.getvalue())
    transaction = DataTableTransaction(
        datatable_id=table.id,
        tenant_id=table.tenant_id,
        transaction_type="snapshot",
        parquet_object_key=key,
        committed_at=datetime.now(timezone.utc),
        schema_snapshot=table.columns,
        idempotency_key=str(uuid.uuid4()),
        row_count=len(result),
    )
    db_session.add(transaction)
    db_session.flush()
    db_session.add(
        DataTableFile(
            datatable_id=table.id,
            tenant_id=table.tenant_id,
            content="data",
            parquet_object_key=key,
            begin_transaction_id=transaction.id,
            row_count=len(result),
        )
    )
    table.live_transaction_id = transaction.id
    db_session.add(table)
    db_session.commit()


def _make_mapping(
    db_session: Session,
    project: Project,
    node_table: DataTable,
    edge_table: DataTable,
) -> NetworkMapping:
    mapping = NetworkMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="probe-mapping",
        node_table_id=node_table.id,
        edge_table_id=edge_table.id,
        node_id_col="id",
        node_label_col="name",
        edge_source_col="source",
        edge_target_col="target",
    )
    db_session.add(mapping)
    db_session.commit()
    db_session.refresh(mapping)
    return mapping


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
    def test_asset_registered_with_correct_metadata(self) -> None:
        defn = get_asset("network_mapping")
        assert defn.key == "network_mapping"
        assert defn.group == "ingestion"
        assert defn.partitions == NETWORK_MAPPINGS_PARTITION_SPEC


class TestDatatableTriggerBridge:
    def test_datatable_event_requests_affected_mapping(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        from backend.modules.asset_graph.sensors.concrete.network_mapping import (
            network_mappings_on_datatable_materialized,
        )

        node = _make_table(
            db_session,
            project,
            columns=[{"name": "id"}, {"name": "name"}],
        )
        edge = _make_table(
            db_session,
            project,
            columns=[{"name": "source"}, {"name": "target"}],
        )
        mapping = _make_mapping(db_session, project, node, edge)
        event = DomainEvent(
            verb="datatable.materialized",
            asset_kind=AssetKind.DATATABLE.value,
            asset_id=node.id,
            tenant_id=project.tenant_id,
            project_id=project.id,
        )

        requests = network_mappings_on_datatable_materialized(
            event=event,
            session=db_session,
        )

        assert len(requests) == 1
        assert requests[0].asset_key == "network_mapping"
        assert requests[0].partition_key == str(mapping.id)
        assert requests[0].include_upstream is False
        assert has_partition_key(db_session, NETWORK_MAPPINGS_PARTITION_SPEC, str(mapping.id))


class TestMissingInputs:
    def test_missing_partition_key_raises(self, db_session: Session) -> None:
        with pytest.raises(NetworkMappingError):
            materialize_network_mapping(context=_make_context(db_session, None))

    def test_invalid_uuid_raises(self, db_session: Session) -> None:
        with pytest.raises(NetworkMappingError):
            materialize_network_mapping(context=_make_context(db_session, "not-a-uuid"))

    def test_missing_mapping_raises(self, db_session: Session) -> None:
        with pytest.raises(NetworkMappingError):
            materialize_network_mapping(context=_make_context(db_session, str(uuid.uuid4())))


class TestHappyPath:
    def test_validates_and_records_materialization(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """The asset computes the graph end-to-end, gets back
        node_count + edge_count, and writes one row to the
        asset_materializations stream so freshness tracking
        works downstream."""
        node_table = _make_table(
            db_session,
            project,
            columns=[{"name": "id", "type": "integer"}, {"name": "name", "type": "text"}],
        )
        edge_table = _make_table(
            db_session,
            project,
            columns=[
                {"name": "source", "type": "integer"},
                {"name": "target", "type": "integer"},
            ],
        )
        _create_backing(
            db_session,
            node_table.pg_table_name,
            "id integer, name text",
            rows=[(1, "alice"), (2, "bob"), (3, "carol")],
        )
        _create_backing(
            db_session,
            edge_table.pg_table_name,
            "source integer, target integer",
            rows=[(1, 2), (2, 3)],
        )
        mapping = _make_mapping(db_session, project, node_table, edge_table)

        result = materialize_network_mapping(
            context=_make_context(db_session, str(mapping.id)),
        )

        assert result["mapping_id"] == str(mapping.id)
        assert result["node_count"] == 3
        assert result["edge_count"] == 2
        assert result["truncated"] is False

        # Materialization event landed in the stream.
        events = list(
            db_session.execute(
                select(AssetMaterialization).where(col(AssetMaterialization.asset_id) == mapping.id)
            )
            .scalars()
            .all()
        )
        assert len(events) == 1
        event = events[0]
        assert event.asset_kind == AssetKind.NETWORK_MAPPING.value
        assert event.metadata_json["node_count"] == 3
        assert event.metadata_json["edge_count"] == 2

    def test_repeat_invocation_appends_event(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """Materialization stream is append-only — re-running
        produces a second row, which is the desired semantic for
        freshness tracking (latest emitted_at wins on read)."""
        node_table = _make_table(
            db_session,
            project,
            columns=[{"name": "id", "type": "integer"}],
        )
        edge_table = _make_table(
            db_session,
            project,
            columns=[
                {"name": "source", "type": "integer"},
                {"name": "target", "type": "integer"},
            ],
        )
        _create_backing(db_session, node_table.pg_table_name, "id integer", rows=[(1,)])
        _create_backing(
            db_session,
            edge_table.pg_table_name,
            "source integer, target integer",
        )
        mapping = NetworkMapping(
            tenant_id=project.tenant_id,
            project_id=project.id,
            display_name="probe",
            node_table_id=node_table.id,
            edge_table_id=edge_table.id,
            node_id_col="id",
            edge_source_col="source",
            edge_target_col="target",
        )
        db_session.add(mapping)
        db_session.commit()
        db_session.refresh(mapping)

        ctx = _make_context(db_session, str(mapping.id))
        materialize_network_mapping(context=ctx)
        materialize_network_mapping(context=ctx)

        events = list(
            db_session.execute(
                select(AssetMaterialization).where(col(AssetMaterialization.asset_id) == mapping.id)
            )
            .scalars()
            .all()
        )
        assert len(events) == 2


class TestErrorMessage:
    def test_wrapped_error_carries_originating_class_name(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """The wrapper message includes ``MappingConfigError`` /
        ``FilterValidationError`` so operators reading
        AssetRunResult.error can distinguish the two without
        digging into the chained exception. ``str(exc)[:500]`` on
        the runner side is what they see; the class name MUST be
        in that string."""
        node_table = _make_table(db_session, project, columns=[{"name": "id", "type": "integer"}])
        edge_table = _make_table(
            db_session,
            project,
            columns=[
                {"name": "source", "type": "integer"},
                {"name": "target", "type": "integer"},
            ],
        )
        _create_backing(db_session, node_table.pg_table_name, "id integer")
        _create_backing(db_session, edge_table.pg_table_name, "source integer, target integer")
        mapping = _make_mapping(db_session, project, node_table, edge_table)
        mapping.node_id_col = "id; DROP TABLE users;--"
        db_session.add(mapping)
        db_session.commit()

        with pytest.raises(NetworkMappingError) as exc_info:
            materialize_network_mapping(context=_make_context(db_session, str(mapping.id)))

        msg = str(exc_info.value)
        assert "MappingConfigError" in msg

    def test_wrapped_error_strips_control_chars(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """A tampered mapping whose error message would carry
        newlines (e.g. a column name with embedded CR/LF) gets
        sanitized before reaching the runner. Pin the defense —
        the runner's 500-char cap is not a log-injection
        defense by itself."""
        node_table = _make_table(db_session, project, columns=[{"name": "id", "type": "integer"}])
        edge_table = _make_table(
            db_session,
            project,
            columns=[
                {"name": "source", "type": "integer"},
                {"name": "target", "type": "integer"},
            ],
        )
        _create_backing(db_session, node_table.pg_table_name, "id integer")
        _create_backing(db_session, edge_table.pg_table_name, "source integer, target integer")
        # Pin the sanitizer behavior directly — a future upstream
        # change that started embedding tampered column values in
        # error messages would otherwise reach the runner with
        # newlines intact.
        from backend.modules.asset_graph.assets.network_mapping import _safe_error_text

        cleaned = _safe_error_text("evil\nFAKE LOG ENTRY level=ERROR\rmore")
        assert "\n" not in cleaned
        assert "\r" not in cleaned
        assert "FAKE LOG ENTRY" in cleaned  # printable content preserved

        # 500-char input → truncated at the asset-side 200-char cap.
        big = "X" * 500
        out = _safe_error_text(big)
        assert "X" * 300 not in out


class TestInvalidConfig:
    def test_unsafe_column_raises(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """When the mapping has an unsafe column name (e.g., post-
        create raw SQL touch), the asset must raise
        NetworkMappingError before any SQL interpolation. Pin the
        defense — the imperative ``GET /graph`` path is protected
        by the same ``ensure_safe_mapping_cols`` check; the asset
        wraps that exception class as NetworkMappingError so the
        runner can decide retry vs skip."""
        node_table = _make_table(
            db_session,
            project,
            columns=[{"name": "id", "type": "integer"}],
        )
        edge_table = _make_table(
            db_session,
            project,
            columns=[
                {"name": "source", "type": "integer"},
                {"name": "target", "type": "integer"},
            ],
        )
        _create_backing(db_session, node_table.pg_table_name, "id integer")
        _create_backing(
            db_session,
            edge_table.pg_table_name,
            "source integer, target integer",
        )
        mapping = NetworkMapping(
            project_id=project.id,
            display_name="probe",
            node_table_id=node_table.id,
            edge_table_id=edge_table.id,
            node_id_col="id",
            edge_source_col="source",
            edge_target_col="target",
        )
        db_session.add(mapping)
        db_session.commit()
        db_session.refresh(mapping)

        # Tamper post-create — bypass the ORM validators that
        # would catch this at write time.
        mapping.node_id_col = "id; DROP TABLE users;--"
        db_session.add(mapping)
        db_session.commit()

        with pytest.raises(NetworkMappingError):
            materialize_network_mapping(context=_make_context(db_session, str(mapping.id)))

    def test_unsafe_pg_table_name_raises(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """When the mapping's node DataTable has a pg_table_name
        that no longer matches the strict allowlist (e.g., post-
        create raw SQL touch on the DataTable row), the asset
        propagates the resulting MappingConfigError as
        NetworkMappingError before any identifier reaches SQL."""
        node_table = _make_table(
            db_session,
            project,
            columns=[{"name": "id", "type": "integer"}],
        )
        edge_table = _make_table(
            db_session,
            project,
            columns=[
                {"name": "source", "type": "integer"},
                {"name": "target", "type": "integer"},
            ],
        )
        _create_backing(db_session, node_table.pg_table_name, "id integer")
        _create_backing(
            db_session,
            edge_table.pg_table_name,
            "source integer, target integer",
        )
        mapping = _make_mapping(db_session, project, node_table, edge_table)

        # Tamper the node table's pg_table_name — this is the
        # data-corruption scenario the existing
        # ``ensure_safe_mapping_cols`` / ``resolve_tables`` guards
        # already catch in the imperative HTTP path. The asset
        # must inherit that protection.
        node_table.pg_table_name = "evil-table; DROP TABLE users;--"
        db_session.add(node_table)
        db_session.commit()

        with pytest.raises(NetworkMappingError):
            materialize_network_mapping(context=_make_context(db_session, str(mapping.id)))
