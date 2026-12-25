from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, cast

import pytest
from sqlmodel import Session

import backend.modules.managed_pipelines.runtime.connector as connector_runtime
import backend.modules.managed_pipelines.runtime.connector_assets as connector_assets
import backend.modules.managed_pipelines.runtime.connector_job_lookup as connector_job_lookup
import backend.modules.managed_pipelines.runtime.connector_lifecycle as connector_lifecycle
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.file_asset import FileAsset
from backend.models.pipelines.enums import ManagedPipelineRunStatus, ManagedPipelineTriggerType
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.runtime.connector import (
    apply_job_to_run_node,
    cancel_pending_and_running,
    reconcile_connector_node,
)
from backend.modules.managed_pipelines.runtime.connector_assets import (
    document_ids_from_job_details,
    job_output_assets,
)

pytestmark = pytest.mark.unit
NOW = datetime(2026, 5, 29, tzinfo=timezone.utc)


def _job(
    *,
    status: str = "complete",
    connector_id: uuid.UUID | None = None,
    tenant_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    result_details: dict | None = None,
) -> IngestionJob:
    return IngestionJob(
        tenant_id=tenant_id or uuid.uuid4(),
        project_id=project_id or uuid.uuid4(),
        started_by=uuid.uuid4(),
        status=status,
        connector_id=connector_id,
        total_files=3,
        processed_files=2,
        skipped_files=1,
        failed_files=0,
        result_details=result_details,
    )


def _run_node() -> ManagedPipelineRunNode:
    return ManagedPipelineRunNode(
        tenant_id=uuid.uuid4(),
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        node_key="sync",
        node_type="connector_sync",
        status=ManagedPipelineRunStatus.PENDING.value,
    )


def _run() -> ManagedPipelineRun:
    return ManagedPipelineRun(
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        definition_version=1,
        run_key=f"manual:{uuid.uuid4()}",
        trigger_reason="manual",
        status=ManagedPipelineRunStatus.RUNNING.value,
    )


class _FakeSession:
    def __init__(self, job: IngestionJob) -> None:
        self.job = job
        self.added: list[Any] = []
        self.flushed = False

    def get(self, model: Any, object_id: Any) -> Any:
        if model is IngestionJob and object_id == self.job.id:
            return self.job
        return None

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    def flush(self) -> None:
        self.flushed = True


class _TableSession:
    def __init__(
        self,
        tables: list[DataTable],
        files: list["FileAsset"] | None = None,
    ) -> None:
        self.tables = tables
        self.files = files or []
        self._pending: list[Any] = []

    def exec(self, stmt: Any) -> "_TableSession":
        # job_output_assets queries DataTable then FileAsset; return the right
        # rows for whichever entity this statement selects.
        entity = stmt.column_descriptions[0]["entity"] if stmt.column_descriptions else None
        self._pending = self.files if entity is FileAsset else self.tables
        return self

    def all(self) -> list[Any]:
        return self._pending


class _ConnectorSession:
    def __init__(self, connector: ConnectorConfig) -> None:
        self.connector = connector
        self.added: list[Any] = []
        self.flushed = False
        self.committed = False

    def get(self, model: Any, object_id: Any) -> Any:
        if model is ConnectorConfig and object_id == self.connector.id:
            return self.connector
        return None

    def get_bind(self) -> Any:
        raise AssertionError("test connector preview should not need a database bind")

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    def flush(self) -> None:
        self.flushed = True

    def commit(self) -> None:
        self.committed = True


class _ConnectorRunSession(_ConnectorSession):
    def __init__(
        self,
        connector: ConnectorConfig,
        run: ManagedPipelineRun,
        *,
        jobs: list[IngestionJob] | None = None,
    ) -> None:
        super().__init__(connector)
        self.run = run
        self.jobs = jobs or []
        self._stmt: Any = None

    def get(self, model: Any, object_id: Any) -> Any:
        if model is ManagedPipelineRun and object_id == self.run.id:
            return self.run
        if model is IngestionJob:
            for job in self.jobs:
                if job.id == object_id:
                    return job
        return super().get(model, object_id)

    def exec(self, stmt: Any) -> "_ConnectorRunSession":
        self._stmt = stmt
        return self

    def all(self) -> list[IngestionJob]:
        stmt_text = str(self._stmt)
        # Connector asset shaping queries data_tables then files; this session
        # only serves ingestion jobs, so return nothing for those entity reads.
        if "data_tables" in stmt_text or "FROM files" in stmt_text:
            return []
        return self.jobs


def test_document_ids_from_job_details_dedupes_known_result_shapes() -> None:
    document_id = uuid.uuid4()
    other_document_id = uuid.uuid4()
    details = {
        "processed_document_ids": [str(document_id), str(document_id)],
        "documents": {"ids": [str(other_document_id)]},
        "provider": {"documents": [{"id": str(document_id)}, "not-a-uuid"]},
    }

    assert document_ids_from_job_details(details) == [document_id, other_document_id]


def test_job_output_assets_preserves_connector_tables_and_documents() -> None:
    connector_id = uuid.uuid4()
    datatable_id = uuid.uuid4()
    document_id = uuid.uuid4()

    assets = job_output_assets(
        _job(
            connector_id=connector_id,
            result_details={
                "provider": {
                    "tables": [
                        {"id": str(datatable_id), "name": "people", "row_count": 3},
                        "malformed",
                    ],
                    "documents": [str(document_id)],
                }
            },
        )
    )

    assert assets == [
        {
            "asset_kind": "ingestion_job",
            "asset_id": assets[0]["asset_id"],
            "role": "connector_sync_job",
            "connector_id": str(connector_id),
        },
        {
            "asset_kind": AssetKind.DATATABLE.value,
            "asset_id": str(datatable_id),
            "role": "connector_output",
            "metadata": {"name": "people", "row_count": 3},
        },
        {
            "asset_kind": AssetKind.DOCUMENT.value,
            "asset_id": str(document_id),
            "role": "connector_output",
        },
    ]


def test_job_output_assets_exposes_passthrough_datatables() -> None:
    connector_id = uuid.uuid4()
    datatable_id = uuid.uuid4()

    assets = job_output_assets(
        _job(
            connector_id=connector_id,
            result_details={
                "provider": {
                    "passthrough_datatables": [
                        {
                            "id": str(datatable_id),
                            "display_name": "Large incoming table",
                            "rows": 3000,
                            "mode": "passthrough",
                        }
                    ],
                }
            },
        )
    )

    assert assets == [
        {
            "asset_kind": "ingestion_job",
            "asset_id": assets[0]["asset_id"],
            "role": "connector_sync_job",
            "connector_id": str(connector_id),
        },
        {
            "asset_kind": AssetKind.DATATABLE.value,
            "asset_id": str(datatable_id),
            "role": "connector_passthrough_datatable",
            "metadata": {
                "display_name": "Large incoming table",
                "rows": 3000,
                "mode": "passthrough",
            },
        },
    ]


def test_job_output_assets_marks_suppressed_connector_outputs_internal() -> None:
    connector_id = uuid.uuid4()
    datatable_id = uuid.uuid4()
    document_id = uuid.uuid4()

    assets = job_output_assets(
        _job(
            connector_id=connector_id,
            result_details={
                "dispatch_context": {"suppress_connector_outputs": True},
                "provider": {
                    "tables": [{"id": str(datatable_id), "name": "ticks"}],
                    "documents": [str(document_id)],
                },
            },
        )
    )

    table_asset = next(asset for asset in assets if asset.get("asset_kind") == "datatable")
    document_asset = next(asset for asset in assets if asset.get("asset_kind") == "document")
    assert table_asset["internal_input_only"] is True
    assert table_asset["hidden_from_operator_outputs"] is True
    assert table_asset["metadata"]["internal_input_only"] is True
    assert document_asset["internal_input_only"] is True
    assert document_asset["hidden_from_operator_outputs"] is True


def test_job_output_assets_includes_existing_connector_tables_for_no_change_job(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector_id = uuid.uuid4()
    project_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    datatable_id = uuid.uuid4()
    job = _job(
        connector_id=connector_id,
        tenant_id=tenant_id,
        project_id=project_id,
        result_details={"dispatch_context": {"source": "managed_pipeline"}},
    )
    table = DataTable(
        id=datatable_id,
        tenant_id=tenant_id,
        project_id=project_id,
        display_name="Wikidata GLP-1 entities",
        pg_table_name="data_project_wikidata_glp1",
        connector_config_id=connector_id,
        row_count=41,
    )
    monkeypatch.setattr(connector_assets, "read_rows", lambda *_args, **_kwargs: object())

    assets = job_output_assets(job, session=cast(Session, _TableSession([table])))

    assert assets == [
        {
            "asset_kind": "ingestion_job",
            "asset_id": str(job.id),
            "role": "connector_sync_job",
            "connector_id": str(connector_id),
        },
        {
            "asset_kind": AssetKind.DATATABLE.value,
            "asset_id": str(datatable_id),
            "role": "connector_output",
            "metadata": {
                "display_name": "Wikidata GLP-1 entities",
                "row_count": 41,
                "source": "existing_connector_table",
            },
        },
    ]


def test_job_output_assets_includes_existing_connector_files_for_no_change_job() -> None:
    """A deduped re-sync must still surface register-mode files (e.g. an S3 .gz)
    so a downstream operation receives them as input."""
    connector_id = uuid.uuid4()
    project_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    file_id = uuid.uuid4()
    job = _job(
        connector_id=connector_id,
        tenant_id=tenant_id,
        project_id=project_id,
        result_details={"dispatch_context": {"source": "managed_pipeline"}},
    )
    file_asset = FileAsset(
        id=file_id,
        tenant_id=tenant_id,
        project_id=project_id,
        name="Catholic parish raw",
        filename="catholic_parish_raw_20260626.jsonl.gz",
        content_type="application/gzip",
        size_bytes=39244827,
        blob_key="blobs/x",
        extra_metadata={"connector_config_id": str(connector_id)},
    )

    assets = job_output_assets(job, session=cast(Session, _TableSession([], files=[file_asset])))

    assert assets == [
        {
            "asset_kind": "ingestion_job",
            "asset_id": str(job.id),
            "role": "connector_sync_job",
            "connector_id": str(connector_id),
        },
        {
            "asset_kind": AssetKind.FILE.value,
            "asset_id": str(file_id),
            "role": "connector_output",
            "metadata": {
                "display_name": "Catholic parish raw",
                "filename": "catholic_parish_raw_20260626.jsonl.gz",
                "content_type": "application/gzip",
                "source": "existing_connector_file",
            },
        },
    ]


def test_job_output_assets_skips_unreadable_existing_connector_tables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector_id = uuid.uuid4()
    project_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    readable_id = uuid.uuid4()
    unreadable_id = uuid.uuid4()
    job = _job(
        connector_id=connector_id,
        tenant_id=tenant_id,
        project_id=project_id,
        result_details={"dispatch_context": {"source": "managed_pipeline"}},
    )
    readable = DataTable(
        id=readable_id,
        tenant_id=tenant_id,
        project_id=project_id,
        display_name="Readable table",
        pg_table_name="data_project_readable",
        connector_config_id=connector_id,
        row_count=1,
    )
    unreadable = DataTable(
        id=unreadable_id,
        tenant_id=tenant_id,
        project_id=project_id,
        display_name="Missing table",
        pg_table_name="data_project_missing",
        connector_config_id=connector_id,
        row_count=1,
    )

    def fake_read_rows(_session: Session, table: DataTable, *, limit: int):
        assert limit == 1
        if table.id == unreadable_id:
            from backend.core.tables.storage.tiered_read import TieredReadError

            raise TieredReadError("live table is gone")
        return object()

    monkeypatch.setattr(connector_assets, "read_rows", fake_read_rows)

    assets = job_output_assets(
        job,
        session=cast(Session, _TableSession([readable, unreadable])),
    )

    assert assets == [
        {
            "asset_kind": "ingestion_job",
            "asset_id": str(job.id),
            "role": "connector_sync_job",
            "connector_id": str(connector_id),
        },
        {
            "asset_kind": AssetKind.DATATABLE.value,
            "asset_id": str(readable_id),
            "role": "connector_output",
            "metadata": {
                "display_name": "Readable table",
                "row_count": 1,
                "source": "existing_connector_table",
            },
        },
    ]


def test_active_dispatch_lock_job_reuses_compatible_running_job(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    project_id = uuid.uuid4()
    job = _job(
        status="running",
        connector_id=connector_id,
        tenant_id=tenant_id,
        project_id=project_id,
        result_details={"connector_config_overrides": {"tickers": ["BTC-USD"]}},
    )
    monkeypatch.setattr(
        connector_job_lookup, "dispatch_lock_owner", lambda _connector_id: str(job.id)
    )

    active = connector_runtime._active_dispatch_lock_job(
        cast(Session, _FakeSession(job)),
        project=Project(id=project_id, tenant_id=tenant_id, name="Project"),
        connector_id=connector_id,
        config_overrides={"tickers": ["BTC-USD"]},
    )

    assert active == job


def test_active_dispatch_lock_job_rejects_incompatible_overrides(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    project_id = uuid.uuid4()
    job = _job(
        status="running",
        connector_id=connector_id,
        tenant_id=tenant_id,
        project_id=project_id,
        result_details={"connector_config_overrides": {"tickers": ["BTC-USD"]}},
    )
    monkeypatch.setattr(
        connector_job_lookup, "dispatch_lock_owner", lambda _connector_id: str(job.id)
    )

    active = connector_runtime._active_dispatch_lock_job(
        cast(Session, _FakeSession(job)),
        project=Project(id=project_id, tenant_id=tenant_id, name="Project"),
        connector_id=connector_id,
        config_overrides={"tickers": ["ETH-USD"]},
    )

    assert active is None


def test_active_dispatch_lock_job_keeps_stale_transient_retry_open_for_scheduler(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    project_id = uuid.uuid4()
    job = _job(
        status="running",
        connector_id=connector_id,
        tenant_id=tenant_id,
        project_id=project_id,
        result_details={
            "phase": "retrying_transient_failure",
            "transient_retry_delay_seconds": 30,
        },
    )
    job.updated_at = NOW - timedelta(seconds=120)
    monkeypatch.setattr(
        connector_job_lookup, "dispatch_lock_owner", lambda _connector_id: str(job.id)
    )
    session = _FakeSession(job)

    active = connector_runtime._active_dispatch_lock_job(
        cast(Session, session),
        project=Project(id=project_id, tenant_id=tenant_id, name="Project"),
        connector_id=connector_id,
        config_overrides={},
    )

    assert active is job
    assert job.status == "running"
    assert job.completed_at is None
    assert session.flushed is False


def test_stream_connector_overlap_without_visible_job_is_coalesced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    project_id = uuid.uuid4()
    connector = ConnectorConfig(
        id=connector_id,
        tenant_id=tenant_id,
        project_id=project_id,
        connector_type="coinbase_market_data",
        display_name="Coinbase market data",
        credentials_encrypted="encrypted",
        config_json={},
        status="active",
    )
    run = _run()
    run.tenant_id = tenant_id
    run.project_id = project_id
    run.trigger_reason = ManagedPipelineTriggerType.STREAM.value
    run_node = _run_node()
    run_node.tenant_id = tenant_id
    run_node.project_id = project_id
    run_node.run_id = run.id
    definition_node = ExecutionNode(
        node_key=run_node.node_key,
        node_type="connector_sync",
        config={
            "connector_id": str(connector_id),
            "dispatch_mode": connector_runtime.CONNECTOR_DISPATCH_MODE_PIPELINE,
        },
        dependencies=[],
        enabled=True,
    )

    monkeypatch.setattr(connector_runtime, "acquire_dispatch_lock", lambda _connector_id: False)
    monkeypatch.setattr(connector_job_lookup, "dispatch_lock_owner", lambda _connector_id: None)
    monkeypatch.setattr(
        connector_runtime,
        "dispatch_connector_sync",
        lambda *_args, **_kwargs: pytest.fail("overlap should not dispatch a new sync"),
    )

    session = _ConnectorRunSession(connector, run)
    connector_runtime.dispatch_connector_node(
        cast(Session, session),
        project=Project(id=project_id, tenant_id=tenant_id, name="Project"),
        definition_node=definition_node,
        run_node=run_node,
        run_nodes={},
        actor_id=uuid.uuid4(),
        now=NOW,
    )

    assert run_node.status == ManagedPipelineRunStatus.SKIPPED.value
    assert run_node.skipped_reason == (
        "connector sync already in progress; coalesced with active sync"
    )
    assert run_node.counts == {"connector_sync_coalesced": 1}
    assert session.flushed is True


def test_stream_connector_dispatch_conflict_is_coalesced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    project_id = uuid.uuid4()
    connector = ConnectorConfig(
        id=connector_id,
        tenant_id=tenant_id,
        project_id=project_id,
        connector_type="coinbase_market_data",
        display_name="Coinbase market data",
        credentials_encrypted="encrypted",
        config_json={},
        status="active",
    )
    run = _run()
    run.tenant_id = tenant_id
    run.project_id = project_id
    run.trigger_reason = ManagedPipelineTriggerType.STREAM.value
    run.input_fingerprints = {"stream_connector_id": str(connector_id)}
    run_node = _run_node()
    run_node.tenant_id = tenant_id
    run_node.project_id = project_id
    run_node.run_id = run.id
    definition_node = ExecutionNode(
        node_key=run_node.node_key,
        node_type="connector_sync",
        config={
            "connector_id": str(connector_id),
            "dispatch_mode": connector_runtime.CONNECTOR_DISPATCH_MODE_PIPELINE,
        },
        dependencies=[],
        enabled=True,
    )
    released: list[uuid.UUID] = []

    monkeypatch.setattr(connector_runtime, "acquire_dispatch_lock", lambda _connector_id: True)
    monkeypatch.setattr(
        connector_runtime,
        "release_dispatch_lock",
        lambda connector_id: released.append(connector_id),
    )

    def _raise_conflict(*_args: Any, **_kwargs: Any) -> uuid.UUID:
        raise connector_runtime.ManagedPipelineConflictError(
            "sync already in progress for this connector"
        )

    monkeypatch.setattr(connector_runtime, "dispatch_connector_sync", _raise_conflict)

    session = _ConnectorRunSession(connector, run)
    connector_runtime.dispatch_connector_node(
        cast(Session, session),
        project=Project(id=project_id, tenant_id=tenant_id, name="Project"),
        definition_node=definition_node,
        run_node=run_node,
        run_nodes={},
        actor_id=uuid.uuid4(),
        now=NOW,
    )

    assert released == [connector_id]
    assert run_node.status == ManagedPipelineRunStatus.SKIPPED.value
    assert run_node.skipped_reason == (
        "connector sync already in progress; coalesced with active sync"
    )
    assert run_node.counts == {"connector_sync_coalesced": 1}
    assert session.flushed is True


def test_stream_sibling_connector_reuses_latest_completed_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector_id = uuid.uuid4()
    stream_connector_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    project_id = uuid.uuid4()
    datatable_id = uuid.uuid4()
    connector = ConnectorConfig(
        id=connector_id,
        tenant_id=tenant_id,
        project_id=project_id,
        connector_type="yahoo_finance_live_market_data",
        display_name="Yahoo Finance live quotes",
        credentials_encrypted="encrypted",
        config_json={},
        status="active",
    )
    latest_job = _job(
        status="complete",
        connector_id=connector_id,
        tenant_id=tenant_id,
        project_id=project_id,
        result_details={
            "connector_config_overrides": {},
            "yahoo_finance_live_market_data": {
                "tables": [
                    {
                        "id": str(datatable_id),
                        "rows": 1,
                        "display_name": "Yahoo Finance live quotes",
                    }
                ]
            },
        },
    )
    run = _run()
    run.tenant_id = tenant_id
    run.project_id = project_id
    run.trigger_reason = ManagedPipelineTriggerType.STREAM.value
    run.input_fingerprints = {"stream_connector_id": str(stream_connector_id)}
    run_node = _run_node()
    run_node.tenant_id = tenant_id
    run_node.project_id = project_id
    run_node.run_id = run.id
    definition_node = ExecutionNode(
        node_key=run_node.node_key,
        node_type="connector_sync",
        config={
            "connector_id": str(connector_id),
            "dispatch_mode": connector_runtime.CONNECTOR_DISPATCH_MODE_PIPELINE,
        },
        dependencies=[],
        enabled=True,
    )

    monkeypatch.setattr(
        connector_runtime,
        "acquire_dispatch_lock",
        lambda *_args, **_kwargs: pytest.fail("sibling stream reuse should not dispatch"),
    )
    monkeypatch.setattr(
        connector_runtime,
        "dispatch_connector_sync",
        lambda *_args, **_kwargs: pytest.fail("sibling stream reuse should not sync"),
    )
    session = _ConnectorRunSession(connector, run, jobs=[latest_job])

    connector_runtime.dispatch_connector_node(
        cast(Session, session),
        project=Project(id=project_id, tenant_id=tenant_id, name="Project"),
        definition_node=definition_node,
        run_node=run_node,
        run_nodes={},
        actor_id=uuid.uuid4(),
        now=NOW,
    )

    assert run_node.status == ManagedPipelineRunStatus.SUCCEEDED.value
    assert run_node.output_assets[0]["asset_kind"] == "ingestion_job"
    assert run_node.output_assets[0]["asset_id"] == str(latest_job.id)
    assert run_node.output_assets[1]["asset_kind"] == AssetKind.DATATABLE.value
    assert run_node.input_fingerprints["definition_node"]
    assert session.flushed is True


def test_manual_connector_overlap_without_visible_job_is_coalesced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    project_id = uuid.uuid4()
    connector = ConnectorConfig(
        id=connector_id,
        tenant_id=tenant_id,
        project_id=project_id,
        connector_type="coinbase_market_data",
        display_name="Coinbase market data",
        credentials_encrypted="encrypted",
        config_json={},
        status="active",
    )
    run = _run()
    run.tenant_id = tenant_id
    run.project_id = project_id
    run.trigger_reason = "manual"
    run_node = _run_node()
    run_node.tenant_id = tenant_id
    run_node.project_id = project_id
    run_node.run_id = run.id
    definition_node = ExecutionNode(
        node_key=run_node.node_key,
        node_type="connector_sync",
        config={
            "connector_id": str(connector_id),
            "dispatch_mode": connector_runtime.CONNECTOR_DISPATCH_MODE_PIPELINE,
        },
        dependencies=[],
        enabled=True,
    )

    monkeypatch.setattr(connector_runtime, "acquire_dispatch_lock", lambda _connector_id: False)
    monkeypatch.setattr(connector_job_lookup, "dispatch_lock_owner", lambda _connector_id: None)

    connector_runtime.dispatch_connector_node(
        cast(Session, _ConnectorRunSession(connector, run)),
        project=Project(id=project_id, tenant_id=tenant_id, name="Project"),
        definition_node=definition_node,
        run_node=run_node,
        run_nodes={},
        actor_id=uuid.uuid4(),
        now=NOW,
    )

    assert run_node.status == ManagedPipelineRunStatus.SKIPPED.value
    assert run_node.skipped_reason == (
        "connector sync already in progress; coalesced with active sync"
    )
    assert run_node.counts == {"connector_sync_coalesced": 1}


def test_apply_job_to_run_node_maps_connector_terminal_status() -> None:
    run_node = _run_node()
    job = _job(status="complete")

    apply_job_to_run_node(run_node, job, now=NOW)

    assert run_node.status == ManagedPipelineRunStatus.SUCCEEDED.value
    assert run_node.counts == {
        "total_files": 3,
        "processed_files": 2,
        "skipped_files": 1,
        "failed_files": 0,
    }
    assert run_node.output_assets[0]["asset_kind"] == "ingestion_job"


def test_apply_job_to_run_node_can_suppress_outputs_without_job_context() -> None:
    run_node = _run_node()
    datatable_id = uuid.uuid4()
    job = _job(
        status="complete",
        result_details={
            "provider": {
                "tables": [{"id": str(datatable_id), "display_name": "Raw ticks"}],
            }
        },
    )

    apply_job_to_run_node(
        run_node,
        job,
        now=NOW,
        suppress_connector_outputs=True,
    )

    table_asset = next(
        asset for asset in run_node.output_assets if asset["asset_kind"] == "datatable"
    )
    assert table_asset["internal_input_only"] is True
    assert table_asset["hidden_from_operator_outputs"] is True
    assert table_asset["metadata"]["internal_input_only"] is True


@pytest.mark.parametrize("mismatch", ["project", "tenant", "connector"])
def test_reconcile_connector_node_rejects_cross_scope_job(mismatch: str) -> None:
    connector_id = uuid.uuid4()
    run_node = _run_node()
    run_node.status = ManagedPipelineRunStatus.RUNNING.value
    job_project_id = run_node.project_id
    job_tenant_id = run_node.tenant_id
    job_connector_id = connector_id
    if mismatch == "project":
        job_project_id = uuid.uuid4()
    elif mismatch == "tenant":
        job_tenant_id = uuid.uuid4()
    elif mismatch == "connector":
        job_connector_id = uuid.uuid4()
    job = _job(
        status="complete",
        connector_id=job_connector_id,
        tenant_id=job_tenant_id,
        project_id=job_project_id,
    )
    run_node.output_assets = [
        {"asset_kind": "ingestion_job", "asset_id": str(job.id), "connector_id": str(connector_id)}
    ]

    changed = reconcile_connector_node(
        cast(Session, _FakeSession(job)),
        run_node,
        NOW,
        max_attempts=1,
    )

    assert changed is True
    assert run_node.status == ManagedPipelineRunStatus.FAILED.value
    assert (
        run_node.error_samples[0]["message"]
        == "connector ingestion job is outside pipeline node scope"
    )


@pytest.mark.parametrize("job_status", ["pending", "complete", "failed", "cancelled"])
def test_cancel_pending_connector_job_releases_dispatch_lock_by_owner(
    monkeypatch: pytest.MonkeyPatch,
    job_status: str,
) -> None:
    connector_id = uuid.uuid4()
    run_node = _run_node()
    job = _job(
        status=job_status,
        connector_id=connector_id,
        tenant_id=run_node.tenant_id,
        project_id=run_node.project_id,
    )
    run_node.status = ManagedPipelineRunStatus.RUNNING.value
    run_node.output_assets = [
        {"asset_kind": "ingestion_job", "asset_id": str(job.id), "connector_id": str(connector_id)}
    ]
    released: list[tuple[uuid.UUID, uuid.UUID | str | None]] = []

    def _release(connector_id: uuid.UUID, owner_job_id: uuid.UUID | str | None = None) -> None:
        released.append((connector_id, owner_job_id))

    monkeypatch.setattr(connector_lifecycle, "release_dispatch_lock", _release)

    cancel_pending_and_running(
        cast(Session, _FakeSession(job)),
        _run(),
        {run_node.node_key: run_node},
        NOW,
    )

    assert released == [(connector_id, job.id)]


def test_cancel_retry_waiting_connector_job_releases_dispatch_lock_by_owner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector_id = uuid.uuid4()
    run_node = _run_node()
    job = _job(
        status="running",
        connector_id=connector_id,
        tenant_id=run_node.tenant_id,
        project_id=run_node.project_id,
        result_details={"phase": "retrying_transient_failure"},
    )
    run_node.status = ManagedPipelineRunStatus.RUNNING.value
    run_node.output_assets = [
        {"asset_kind": "ingestion_job", "asset_id": str(job.id), "connector_id": str(connector_id)}
    ]
    released: list[tuple[uuid.UUID, uuid.UUID | str | None]] = []
    cleared: list[uuid.UUID] = []
    cancel_flags: list[uuid.UUID] = []

    def _release(connector_id: uuid.UUID, owner_job_id: uuid.UUID | str | None = None) -> None:
        released.append((connector_id, owner_job_id))

    monkeypatch.setattr(connector_lifecycle, "release_dispatch_lock", _release)
    monkeypatch.setattr(
        connector_lifecycle,
        "clear_cancel_flag",
        lambda job_id: cleared.append(job_id),
    )
    monkeypatch.setattr(
        connector_lifecycle,
        "set_cancel_flag",
        lambda job_id: cancel_flags.append(job_id),
    )

    cancel_pending_and_running(
        cast(Session, _FakeSession(job)),
        _run(),
        {run_node.node_key: run_node},
        NOW,
    )

    assert job.status == "cancelled"
    assert job.completed_at == NOW
    assert job.error_message == "cancelled before connector retry started"
    assert released == [(connector_id, job.id)]
    assert cleared == [job.id]
    assert cancel_flags == []


def test_cancel_active_running_connector_job_keeps_dispatch_lock_until_worker_exits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector_id = uuid.uuid4()
    run_node = _run_node()
    job = _job(
        status="running",
        connector_id=connector_id,
        tenant_id=run_node.tenant_id,
        project_id=run_node.project_id,
        result_details={"phase": "processing_source_files"},
    )
    run_node.status = ManagedPipelineRunStatus.RUNNING.value
    run_node.output_assets = [
        {"asset_kind": "ingestion_job", "asset_id": str(job.id), "connector_id": str(connector_id)}
    ]
    released: list[tuple[uuid.UUID, uuid.UUID | str | None]] = []
    cancel_flags: list[uuid.UUID] = []

    def _release(connector_id: uuid.UUID, owner_job_id: uuid.UUID | str | None = None) -> None:
        released.append((connector_id, owner_job_id))

    monkeypatch.setattr(connector_lifecycle, "release_dispatch_lock", _release)
    monkeypatch.setattr(
        connector_lifecycle,
        "set_cancel_flag",
        lambda job_id: cancel_flags.append(job_id),
    )

    cancel_pending_and_running(
        cast(Session, _FakeSession(job)),
        _run(),
        {run_node.node_key: run_node},
        NOW,
    )

    assert job.status == "running"
    assert released == []
    assert cancel_flags == [job.id]


class _PersistSession:
    """Minimal session capturing add/flush for config-persistence tests."""

    def __init__(self) -> None:
        self.added: list[Any] = []
        self.flushed = False

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    def flush(self) -> None:
        self.flushed = True


def _s3_connector(config_json: dict[str, Any]) -> ConnectorConfig:
    return ConnectorConfig(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        connector_type="s3",
        display_name="Amazon S3",
        credentials_encrypted="encrypted",
        config_json=config_json,
        status="active",
    )


def test_persist_connector_node_config_stores_node_settings_on_empty_connector() -> None:
    connector = _s3_connector({})
    session = _PersistSession()

    connector_runtime._persist_connector_node_config(
        cast(Session, session),
        connector=connector,
        config_overrides={
            "bucket": "lodge-web-corpus-raw-20260608-mark",
            "region": "us-east-2",
            "prefix": "web-corpus/catholic-parish-outreach/2026-06-26/",
        },
    )

    assert connector.config_json["bucket"] == "lodge-web-corpus-raw-20260608-mark"
    assert connector.config_json["region"] == "us-east-2"
    assert connector.config_json["prefix"] == "web-corpus/catholic-parish-outreach/2026-06-26/"
    assert connector in session.added
    assert session.flushed is True


def test_persist_connector_node_config_merges_without_blanking_existing() -> None:
    connector = _s3_connector({"bucket": "b", "region": "us-east-2", "prefix": "old/"})
    session = _PersistSession()

    # A run that only carries a new prefix must not drop bucket/region.
    connector_runtime._persist_connector_node_config(
        cast(Session, session),
        connector=connector,
        config_overrides={"prefix": "new/"},
    )

    assert connector.config_json == {"bucket": "b", "region": "us-east-2", "prefix": "new/"}


def test_persist_connector_node_config_ignores_unknown_keys_and_no_op() -> None:
    connector = _s3_connector({"bucket": "b", "region": "us-east-2"})
    session = _PersistSession()

    # Only schema keys persist; transient runtime keys are dropped, and an
    # override identical to the stored config writes nothing.
    connector_runtime._persist_connector_node_config(
        cast(Session, session),
        connector=connector,
        config_overrides={"bucket": "b", "region": "us-east-2", "_run_token": "x"},
    )

    assert connector.config_json == {"bucket": "b", "region": "us-east-2"}
    assert "_run_token" not in connector.config_json
    assert session.flushed is False  # no change -> no write


def test_persist_connector_node_config_skips_empty_overrides() -> None:
    connector = _s3_connector({"bucket": "b", "region": "us-east-2"})
    session = _PersistSession()

    connector_runtime._persist_connector_node_config(
        cast(Session, session),
        connector=connector,
        config_overrides={},
    )

    assert connector.config_json == {"bucket": "b", "region": "us-east-2"}
    assert session.flushed is False


# --- Stale-job watchdog: a connector node must never wait on a job forever ---


def _stale_scenario(
    *,
    job_status: str,
    attempt_count: int = 0,
    created_delta: timedelta | None = None,
    started_delta: timedelta | None = None,
    updated_delta: timedelta | None = None,
    result_details: dict | None = None,
) -> tuple[uuid.UUID, ManagedPipelineRunNode, IngestionJob]:
    connector_id = uuid.uuid4()
    run_node = _run_node()
    run_node.status = ManagedPipelineRunStatus.RUNNING.value
    run_node.attempt_count = attempt_count
    job = _job(
        status=job_status,
        connector_id=connector_id,
        tenant_id=run_node.tenant_id,
        project_id=run_node.project_id,
        result_details=result_details,
    )
    if created_delta is not None:
        job.created_at = NOW - created_delta
    if started_delta is not None:
        job.started_at = NOW - started_delta
    if updated_delta is not None:
        job.updated_at = NOW - updated_delta
    run_node.output_assets = [
        {"asset_kind": "ingestion_job", "asset_id": str(job.id), "connector_id": str(connector_id)}
    ]
    return connector_id, run_node, job


def _stub_lock_helpers(monkeypatch: pytest.MonkeyPatch) -> list[tuple[uuid.UUID, Any]]:
    released: list[tuple[uuid.UUID, Any]] = []
    monkeypatch.setattr(
        connector_lifecycle,
        "release_dispatch_lock",
        lambda cid, owner_job_id=None: released.append((cid, owner_job_id)),
    )
    monkeypatch.setattr(connector_lifecycle, "clear_cancel_flag", lambda job_id: None)
    return released


def test_reconcile_retries_stale_unclaimed_pending_job(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A pending job that never started: its queued message was lost. The node
    # resets to PENDING to re-dispatch, and the attempt is handed back so broker
    # loss does not consume the retry budget.
    connector_id, run_node, job = _stale_scenario(
        job_status="pending", attempt_count=1, created_delta=timedelta(hours=25)
    )
    released = _stub_lock_helpers(monkeypatch)

    changed = reconcile_connector_node(
        cast(Session, _FakeSession(job)), run_node, NOW, max_attempts=3
    )

    assert changed is True
    assert job.status == "cancelled"
    assert job.completed_at == NOW
    assert run_node.status == ManagedPipelineRunStatus.PENDING.value
    assert run_node.attempt_count == 0  # handed back
    assert "never started" in run_node.error_samples[0]["message"]
    assert released == [(connector_id, job.id)]


def test_reconcile_unclaimed_pending_retries_even_past_max_attempts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Broker loss is infrastructural, not the sync's fault: an unclaimed job must
    # keep retrying rather than fail the run, even when attempts look exhausted.
    _connector_id, run_node, job = _stale_scenario(
        job_status="pending", attempt_count=3, created_delta=timedelta(hours=25)
    )
    _stub_lock_helpers(monkeypatch)

    changed = reconcile_connector_node(
        cast(Session, _FakeSession(job)), run_node, NOW, max_attempts=3
    )

    assert changed is True
    assert job.status == "cancelled"
    assert run_node.status == ManagedPipelineRunStatus.PENDING.value
    assert run_node.attempt_count == 2  # handed back, not failed


def test_reconcile_keeps_waiting_on_fresh_pending_job(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A recently queued job is normal active work: keep waiting, do not cancel.
    _connector_id, run_node, job = _stale_scenario(
        job_status="pending", created_delta=timedelta(minutes=30)
    )
    _stub_lock_helpers(monkeypatch)

    changed = reconcile_connector_node(
        cast(Session, _FakeSession(job)), run_node, NOW, max_attempts=3
    )

    assert changed is False
    assert job.status == "pending"
    assert run_node.status == ManagedPipelineRunStatus.RUNNING.value


def test_reconcile_retries_stale_claimed_running_job_with_attempts_left(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A worker that started and died consumes an attempt (unlike a lost message),
    # so with budget left the node retries.
    _connector_id, run_node, job = _stale_scenario(
        job_status="running",
        attempt_count=1,
        started_delta=timedelta(hours=6),
        updated_delta=timedelta(hours=6),
    )
    _stub_lock_helpers(monkeypatch)

    changed = reconcile_connector_node(
        cast(Session, _FakeSession(job)), run_node, NOW, max_attempts=3
    )

    assert changed is True
    assert job.status == "cancelled"
    assert run_node.status == ManagedPipelineRunStatus.PENDING.value
    assert run_node.attempt_count == 1  # NOT handed back: the worker ran


def test_reconcile_fails_stale_claimed_running_job_at_max_attempts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Started but silent well past the actor's 4h limit -> the worker died
    # without finalising (the case notify_shutdown cannot catch). Out of
    # attempts, it fails terminally.
    _connector_id, run_node, job = _stale_scenario(
        job_status="running",
        attempt_count=3,
        started_delta=timedelta(hours=6),
        updated_delta=timedelta(hours=6),
    )
    _stub_lock_helpers(monkeypatch)

    changed = reconcile_connector_node(
        cast(Session, _FakeSession(job)), run_node, NOW, max_attempts=3
    )

    assert changed is True
    assert job.status == "cancelled"
    assert run_node.status == ManagedPipelineRunStatus.FAILED.value
    assert "never reported a result" in run_node.error_samples[0]["message"]


def test_reconcile_keeps_waiting_on_job_awaiting_transient_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A job parked on a scheduled transient retry is legitimately waiting even
    # if old; its retry message is in flight, so it must NOT be reaped.
    _connector_id, run_node, job = _stale_scenario(
        job_status="running",
        started_delta=timedelta(hours=8),
        updated_delta=timedelta(hours=8),
        result_details={"phase": "retrying_transient_failure"},
    )
    _stub_lock_helpers(monkeypatch)

    changed = reconcile_connector_node(
        cast(Session, _FakeSession(job)), run_node, NOW, max_attempts=3
    )

    assert changed is False
    assert job.status == "running"
    assert run_node.status == ManagedPipelineRunStatus.RUNNING.value


def test_replay_settings_apply_to_the_dispatch_only_never_the_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.modules.managed_pipelines.connector_pipelines.reruns import (
        REPLAY_CONNECTOR_CONFIG_KEY,
    )

    connector = _s3_connector({"bucket": "b", "region": "us-east-2", "prefix": "saved/"})
    run = _run()
    run.tenant_id = connector.tenant_id
    run.project_id = connector.project_id
    run.trigger_reason = "manual"
    run_node = _run_node()
    run_node.tenant_id = connector.tenant_id
    run_node.project_id = connector.project_id
    run_node.run_id = run.id
    run.input_fingerprints = {
        REPLAY_CONNECTOR_CONFIG_KEY: {run_node.node_key: {"prefix": "as-produced/"}}
    }
    definition_node = ExecutionNode(
        node_key=run_node.node_key,
        node_type="connector_sync",
        config={
            "connector_id": str(connector.id),
            "dispatch_mode": connector_runtime.CONNECTOR_DISPATCH_MODE_PIPELINE,
            "connector_config": {"prefix": "step/"},
        },
        dependencies=[],
        enabled=True,
    )
    dispatched: list[dict[str, Any]] = []

    def _dispatch(*_args: Any, **kwargs: Any) -> uuid.UUID:
        dispatched.append(kwargs)
        return uuid.uuid4()

    monkeypatch.setattr(connector_runtime, "recover_stale_dispatch_lock", lambda *_a: None)
    monkeypatch.setattr(connector_runtime, "acquire_dispatch_lock", lambda _connector_id: True)
    monkeypatch.setattr(connector_runtime, "run_event_ids", lambda *_args: [])
    monkeypatch.setattr(connector_runtime, "dispatch_connector_sync", _dispatch)

    connector_runtime.dispatch_connector_node(
        cast(Session, _ConnectorRunSession(connector, run)),
        project=Project(id=connector.project_id, tenant_id=connector.tenant_id, name="Project"),
        definition_node=definition_node,
        run_node=run_node,
        run_nodes={},
        actor_id=uuid.uuid4(),
        now=NOW,
    )

    # The step's own setting is saved on the connection; the replay's is not.
    assert connector.config_json == {"bucket": "b", "region": "us-east-2", "prefix": "step/"}
    [call] = dispatched
    assert call["config_overrides"] == {"prefix": "as-produced/"}
