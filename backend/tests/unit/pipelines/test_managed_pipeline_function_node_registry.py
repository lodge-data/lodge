from __future__ import annotations

import uuid
from base64 import b64encode
from contextlib import nullcontext
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import backend.modules.managed_pipelines.function_inputs as _function_inputs_module
import backend.modules.managed_pipelines.function_materialize as _function_materialize
import backend.modules.managed_pipelines.function_runtime as _function_runtime
from backend.core.functions._function_runner import _safe_builtins
from backend.models.automation import Function
from backend.models.documents.documents import Document
from backend.models.file_asset import FileAsset
from backend.models.pipelines.enums import ManagedPipelineNodeType
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.function_runtime import (
    _allowed_import_roots,
    _blocked_import_roots,
    _execute_function_subprocess,
    _function_inputs,
    _materialize_inline_outputs,
    _run_function_subprocess,
    _validate_output_manifest,
    _validate_preview_manifest,
)
from backend.modules.managed_pipelines.function_settings import validate_function_settings
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.nodes.base import base_definition_for_node_type
from backend.modules.managed_pipelines.nodes.registry import (
    definition_for_node_config,
    node_definitions_payload,
)


def test_function_run_is_registry_backed_node_type() -> None:
    definition = base_definition_for_node_type(ManagedPipelineNodeType.FUNCTION_RUN.value)

    assert definition is not None
    assert definition.category == "function"
    assert definition.runtime_handler == "function_run"
    assert definition.executable_required_config == frozenset({"function_id"})
    assert "settings" in definition.optional_config
    assert "input_row_limit" not in definition.optional_config
    assert "input_row_limit" not in definition.draft_config_schema["properties"]
    assert [port.asset_kind for port in definition.output_ports] == ["primitive_asset_bundle"]


def test_function_run_surfaces_in_node_type_payload() -> None:
    payload = node_definitions_payload()
    function_nodes = [
        item for item in payload if item["node_type"] == ManagedPipelineNodeType.FUNCTION_RUN.value
    ]

    assert len(function_nodes) == 1
    assert function_nodes[0]["category"] == "function"
    assert function_nodes[0]["runtime_handler"] == "function_run"


def test_function_success_is_committed_before_downstream_dispatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = Project(id=uuid.uuid4(), tenant_id=uuid.uuid4(), name="Progress")
    function = Function(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Shape rows",
        source_code="def run(context):\n    return {'outputs': []}\n",
        package_requirements=[],
    )
    run_node = ManagedPipelineRunNode(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        node_key="shape_rows",
        node_type=ManagedPipelineNodeType.FUNCTION_RUN.value,
    )
    definition_node = ExecutionNode(
        node_key=run_node.node_key,
        node_type=run_node.node_type,
        config={"function_id": str(function.id)},
        dependencies=[],
        enabled=True,
    )
    session = MagicMock()
    session.get.side_effect = lambda model, _id: (
        function if model is Function else SimpleNamespace()
    )

    import backend.modules.managed_pipelines.actor_access as actor_access
    import backend.modules.managed_pipelines.runtime.snapshot_capture as snapshot_capture

    monkeypatch.setattr(actor_access, "run_actor", lambda *_a: uuid.uuid4())
    monkeypatch.setattr(actor_access, "actor_reader", lambda *_a: nullcontext(session))
    monkeypatch.setattr(snapshot_capture, "seal_function_inputs", lambda *_a, **_k: None)

    monkeypatch.setattr(_function_runtime, "_validate_function_boundary_policy", lambda _f: None)
    monkeypatch.setattr(_function_runtime, "_missing_package_approvals", lambda *_a: [])
    monkeypatch.setattr(_function_runtime, "_allowed_import_roots", lambda _p: set())
    monkeypatch.setattr(_function_runtime, "_blocked_import_roots", lambda *_a: [])
    monkeypatch.setattr(_function_runtime, "validate_function_settings", lambda *_a: {})
    monkeypatch.setattr(_function_runtime, "_function_inputs", lambda *_a, **_k: [])
    monkeypatch.setattr(_function_runtime, "get_pipeline_run", lambda *_a, **_k: SimpleNamespace())
    monkeypatch.setattr(_function_runtime._events, "emit_node_progress", lambda *_a, **_k: None)
    monkeypatch.setattr(
        _function_runtime,
        "_execute_function_subprocess",
        lambda *_a, **_k: {"outputs": []},
    )
    monkeypatch.setattr(_function_runtime, "_materialize_inline_outputs", lambda *_a: _a[-1])
    monkeypatch.setattr(_function_runtime, "_validate_output_manifest", lambda *_a: [])

    _function_runtime.dispatch_function_node(
        session,
        project=project,
        definition_node=definition_node,
        run_node=run_node,
        run_nodes={},
        actor_id=None,
        now=datetime.now(timezone.utc),
    )

    assert run_node.status == "succeeded"
    assert session.commit.call_count == 2


def test_agent_run_is_registry_backed_node_type() -> None:
    definition = base_definition_for_node_type(ManagedPipelineNodeType.AGENT_RUN.value)

    assert definition is not None
    assert definition.category == "agent"
    assert definition.runtime_handler == "agent_run"
    assert definition.executable_required_config == frozenset({"agent_task_id"})
    assert "settings" in definition.optional_config
    assert [port.asset_kind for port in definition.output_ports] == ["primitive_asset_bundle"]


def test_agent_run_surfaces_in_node_type_payload() -> None:
    payload = node_definitions_payload()
    agent_nodes = [
        item for item in payload if item["node_type"] == ManagedPipelineNodeType.AGENT_RUN.value
    ]

    assert len(agent_nodes) == 1
    assert agent_nodes[0]["category"] == "agent"
    assert agent_nodes[0]["runtime_handler"] == "agent_run"


def test_stream_analytics_is_registry_backed_node_type() -> None:
    definition = base_definition_for_node_type(ManagedPipelineNodeType.STREAM_ANALYTICS.value)

    assert definition is not None
    assert definition.category == "analytics"
    assert definition.runtime_handler == "stream_analytics"
    assert "value_column" in definition.optional_config
    assert [port.asset_kind for port in definition.input_ports] == ["datatable"]
    assert [port.asset_kind for port in definition.output_ports] == ["primitive_asset_bundle"]


def test_stream_analytics_surfaces_in_node_type_payload() -> None:
    payload = node_definitions_payload()
    analytics_nodes = [
        item
        for item in payload
        if item["node_type"] == ManagedPipelineNodeType.STREAM_ANALYTICS.value
    ]

    assert len(analytics_nodes) == 1
    assert analytics_nodes[0]["category"] == "analytics"
    assert analytics_nodes[0]["runtime_handler"] == "stream_analytics"


def test_prebuilt_writeback_nodes_expose_generated_config_schemas() -> None:
    payload = node_definitions_payload()
    by_key = {item["key"]: item for item in payload}

    notification_schema = by_key["notification:channel"]["draft_config_schema"]
    assert notification_schema["properties"]["channel_id"]["format"] == "uuid"
    assert notification_schema["properties"]["severity"]["enum"] == [
        "info",
        "warning",
        "critical",
    ]

    webhook_schema = by_key["webhook:external"]["draft_config_schema"]
    assert webhook_schema["required"] == ["webhook_subscription_id"]
    assert webhook_schema["properties"]["webhook_subscription_id"]["x-lodge-picker"] == (
        "webhook_subscription"
    )


def test_function_run_definition_resolves_from_node_config() -> None:
    definition = definition_for_node_config(
        ManagedPipelineNodeType.FUNCTION_RUN.value,
        {"function_id": "00000000-0000-0000-0000-000000000000"},
    )

    assert definition is not None
    assert definition.key == "function"


def test_function_manifest_rejects_unknown_uuid_asset_kind() -> None:
    project = Project(id=uuid.uuid4(), name="Audit", tenant_id=uuid.uuid4())

    with pytest.raises(ManagedPipelineValidationError, match="not an addressable"):
        _validate_output_manifest(
            SimpleNamespace(),
            project,
            {"outputs": [{"asset_kind": "definitely_not_an_asset", "asset_id": str(uuid.uuid4())}]},
        )


def test_function_manifest_rejects_unmaterialized_datatable_output() -> None:
    project = Project(id=uuid.uuid4(), name="Audit", tenant_id=uuid.uuid4())

    with pytest.raises(ManagedPipelineValidationError, match="datatable output"):
        _validate_output_manifest(
            SimpleNamespace(),
            project,
            {
                "outputs": [
                    {
                        "asset_kind": AssetKind.DATATABLE.value,
                        "asset_id": None,
                    }
                ]
            },
        )


def test_function_import_scan_rejects_unapproved_external_import() -> None:
    allowed = _allowed_import_roots([])

    assert _blocked_import_roots("import os\n", allowed) == ["os"]
    assert _blocked_import_roots("import json\n", allowed) == []


def test_function_runner_import_guard_rejects_unapproved_runtime_import() -> None:
    safe_builtins = _safe_builtins({"json"})
    guarded_import = safe_builtins["__import__"]

    guarded_import("json")
    assert "open" not in safe_builtins
    assert "globals" not in safe_builtins
    assert "locals" not in safe_builtins
    with pytest.raises(ImportError):
        guarded_import("os")


def test_function_runtime_fails_closed_when_no_sandbox_available(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    # Linux host where neither bubblewrap nor unshare can create namespaces
    # and unsandboxed runs are not allowed: the function runner must refuse
    # rather than execute generated code unconfined.
    os_launch = _function_runtime.os_launch
    os_launch.reset_probe_cache_for_tests()
    monkeypatch.setattr(os_launch, "_is_linux", lambda: True)
    monkeypatch.setattr(os_launch, "_probe_bwrap", lambda: False)
    monkeypatch.setattr(os_launch, "_probe_unshare", lambda: False)
    monkeypatch.delenv(os_launch.ALLOW_UNSANDBOXED_ENV, raising=False)

    with pytest.raises(ManagedPipelineValidationError, match="sandboxing is unavailable"):
        _run_function_subprocess(["python", "runner.py"], {}, workdir=tmp_path)
    os_launch.reset_probe_cache_for_tests()


def test_function_runtime_maps_timeout_to_validation_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_run(*args, **kwargs):  # noqa: ANN002, ANN003, ARG001
        raise _function_runtime.subprocess.TimeoutExpired(cmd="runner", timeout=45)

    monkeypatch.setattr(_function_runtime.os_launch, "run_sandboxed_subprocess", fake_run)
    function = Function(
        id=uuid.uuid4(), project_id=uuid.uuid4(), name="solver", source_code="def run(c): pass"
    )

    with pytest.raises(
        ManagedPipelineValidationError,
        match="^solver ran longer than the 45 seconds a run is allowed and was stopped",
    ):
        _execute_function_subprocess(function, {"inputs": []}, set())


def test_function_inputs_hydrate_upstream_datatable_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = Project(id=uuid.uuid4(), tenant_id=uuid.uuid4(), name="Audit")
    datatable = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Claims extract",
        pg_table_name=f"data_{uuid.uuid4().hex}",
        columns=[{"name": "claim_id", "type": "TEXT"}],
        row_count=2,
    )

    class FakeSession:
        def get(self, model, key):  # noqa: ANN001
            assert model is DataTable
            assert key == datatable.id
            return datatable

    def fake_read_rows(session, table, *, limit):  # noqa: ANN001
        assert isinstance(session, FakeSession)
        assert table is datatable
        assert limit is None
        return SimpleNamespace(
            rows=[{"claim_id": "C-001"}, {"claim_id": "C-002"}],
            columns=["claim_id"],
            source="transaction",
        )

    monkeypatch.setattr(_function_inputs_module, "read_rows", fake_read_rows)

    inputs = _function_inputs(
        FakeSession(),
        project,
        SimpleNamespace(
            config={"input_row_limit": 1},
            dependencies=[{"node_key": "sync_claims"}],
        ),
        {
            "sync_claims": SimpleNamespace(
                output_assets=[
                    {
                        "asset_kind": AssetKind.DATATABLE.value,
                        "asset_id": str(datatable.id),
                        "role": "connector_output",
                    }
                ]
            )
        },
    )

    assert inputs == [
        {
            "upstream_node_key": "sync_claims",
            "asset_kind": AssetKind.DATATABLE.value,
            "asset_id": str(datatable.id),
            "role": "connector_output",
            "display_name": "Claims extract",
            "columns": ["claim_id"],
            "rows": [{"claim_id": "C-001"}, {"claim_id": "C-002"}],
            "row_count": 2,
            "rows_truncated": False,
            "row_limit": None,
            "read_source": "transaction",
        }
    ]


def test_function_inputs_hydrate_static_document_blob(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = Project(id=uuid.uuid4(), tenant_id=uuid.uuid4(), name="Audit")
    document = Document(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="SoD evaluator.xlsm",
        source_path="SoD evaluator.xlsm",
        mime_type="application/vnd.ms-excel.sheet.macroenabled.12",
        chunk_count=0,
        processing_status="complete",
        original_blob_key="documents/project/document.bin",
        kind="structured",
    )
    blob = b"PK\x03\x04workbook bytes"

    class FakeSession:
        def get(self, model, key):  # noqa: ANN001
            assert model is Document
            assert key == document.id
            return document

    class FakeStorage:
        def get(self, key):  # noqa: ANN001
            assert key == document.original_blob_key
            return blob

    monkeypatch.setattr(_function_inputs_module, "get_object_storage", lambda: FakeStorage())

    inputs = _function_inputs(
        FakeSession(),
        project,
        SimpleNamespace(
            config={
                "static_input_assets": [
                    {
                        "asset_kind": AssetKind.DOCUMENT.value,
                        "asset_id": str(document.id),
                        "display_name": "Uploaded workbook",
                    }
                ]
            },
            dependencies=[],
        ),
        {},
    )

    assert inputs[0]["asset_kind"] == AssetKind.DOCUMENT.value
    assert inputs[0]["display_name"] == document.title
    assert inputs[0]["mime_type"] == document.mime_type
    assert inputs[0]["has_original_blob"] is True
    assert inputs[0]["content_base64"] == b64encode(blob).decode("ascii")
    assert inputs[0]["size_bytes"] == len(blob)


def test_function_inputs_hydrate_static_file_blob(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = Project(id=uuid.uuid4(), tenant_id=uuid.uuid4(), name="Audit")
    file_asset = FileAsset(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="SoD evaluator",
        filename="SoD evaluator.xlsm",
        content_type="application/vnd.ms-excel.sheet.macroenabled.12",
        size_bytes=18,
        blob_key="files/project/file.bin",
    )
    blob = b"PK\x03\x04workbook bytes"

    class FakeSession:
        def get(self, model, key):  # noqa: ANN001
            assert model is FileAsset
            assert key == file_asset.id
            return file_asset

    class FakeStorage:
        def get(self, key):  # noqa: ANN001
            assert key == file_asset.blob_key
            return blob

    monkeypatch.setattr(_function_inputs_module, "get_object_storage", lambda: FakeStorage())

    inputs = _function_inputs(
        FakeSession(),
        project,
        SimpleNamespace(
            config={
                "static_input_assets": [
                    {
                        "asset_kind": AssetKind.FILE.value,
                        "asset_id": str(file_asset.id),
                        "display_name": "Uploaded workbook",
                    }
                ]
            },
            dependencies=[],
        ),
        {},
    )

    assert inputs[0]["asset_kind"] == AssetKind.FILE.value
    assert inputs[0]["display_name"] == file_asset.name
    assert inputs[0]["filename"] == file_asset.filename
    assert inputs[0]["content_type"] == file_asset.content_type
    assert inputs[0]["has_original_blob"] is True
    assert inputs[0]["read_hint"] == (
        "Use run_python action=list_files, then read the staged "
        "inputs/SoD evaluator.xlsm file with the appropriate native library."
    )
    assert inputs[0]["content_base64"] == b64encode(blob).decode("ascii")
    assert inputs[0]["size_bytes"] == file_asset.size_bytes


def test_function_inputs_hydrate_upstream_file_blob(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = Project(id=uuid.uuid4(), tenant_id=uuid.uuid4(), name="Audit")
    file_asset = FileAsset(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Church crawl bundle",
        filename="pages.jsonl.gz",
        content_type="application/gzip",
        size_bytes=18,
        blob_key="files/project/pages.bin",
    )
    blob = b"\x1f\x8braw crawl bytes"

    class FakeSession:
        def get(self, model, key):  # noqa: ANN001
            assert model is FileAsset
            assert key == file_asset.id
            return file_asset

    class FakeStorage:
        def get(self, key):  # noqa: ANN001
            assert key == file_asset.blob_key
            return blob

    monkeypatch.setattr(_function_inputs_module, "get_object_storage", lambda: FakeStorage())

    inputs = _function_inputs(
        FakeSession(),
        project,
        SimpleNamespace(config={}, dependencies=[{"node_key": "sync_s3"}]),
        {
            "sync_s3": SimpleNamespace(
                output_assets=[
                    {
                        "asset_kind": AssetKind.FILE.value,
                        "asset_id": str(file_asset.id),
                        "role": "connector_output",
                    }
                ]
            )
        },
    )

    assert inputs[0]["upstream_node_key"] == "sync_s3"
    assert inputs[0]["asset_kind"] == AssetKind.FILE.value
    assert inputs[0]["display_name"] == file_asset.name
    assert inputs[0]["filename"] == file_asset.filename
    assert inputs[0]["content_type"] == file_asset.content_type
    assert inputs[0]["content_base64"] == b64encode(blob).decode("ascii")


def test_function_preview_manifest_sanitizes_non_finite_json_values() -> None:
    manifest = _function_runtime._json_safe(
        {
            "outputs": [
                {
                    "asset_kind": AssetKind.DATATABLE.value,
                    "rows": [
                        {"symbol": "BTC", "price": float("nan"), "volume": float("inf")},
                    ],
                    "columns": ["symbol", "price", "volume"],
                }
            ]
        }
    )

    validated = _validate_preview_manifest(manifest)

    assert validated["outputs"][0]["rows"] == [{"symbol": "BTC", "price": None, "volume": None}]


def test_function_inputs_accept_project_scoped_global_datatable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = Project(id=uuid.uuid4(), tenant_id=uuid.uuid4(), name="Audit")
    datatable = DataTable(
        id=uuid.uuid4(),
        tenant_id=None,
        project_id=project.id,
        display_name="Connector table",
        pg_table_name=f"data_{uuid.uuid4().hex}",
        columns=[{"name": "symbol", "type": "TEXT"}],
        row_count=1,
    )

    class FakeSession:
        def get(self, model, key):  # noqa: ANN001
            assert model is DataTable
            assert key == datatable.id
            return datatable

    def fake_read_rows(session, table, *, limit):  # noqa: ANN001
        assert isinstance(session, FakeSession)
        assert table is datatable
        assert limit is None
        return SimpleNamespace(
            rows=[{"symbol": "BTC-USD"}],
            columns=["symbol"],
            source="transaction",
        )

    monkeypatch.setattr(_function_inputs_module, "read_rows", fake_read_rows)

    inputs = _function_inputs(
        FakeSession(),
        project,
        SimpleNamespace(config={}, dependencies=[{"node_key": "sync_prices"}]),
        {
            "sync_prices": SimpleNamespace(
                output_assets=[
                    {
                        "asset_kind": AssetKind.DATATABLE.value,
                        "asset_id": str(datatable.id),
                        "role": "connector_output",
                    }
                ]
            )
        },
    )

    assert inputs[0]["display_name"] == "Connector table"
    assert inputs[0]["rows"] == [{"symbol": "BTC-USD"}]


def test_function_inputs_ignores_deprecated_datatable_row_limit() -> None:
    project = Project(id=uuid.uuid4(), tenant_id=uuid.uuid4(), name="Audit")

    assert (
        _function_inputs(
            SimpleNamespace(),
            project,
            SimpleNamespace(config={"input_row_limit": 0}, dependencies=[]),
            {},
        )
        == []
    )


class _MaterializeSession:
    """No persisted run or prior output table, so no lineage edge is recorded."""

    def get(self, model, key):  # noqa: ANN001, ARG002
        return None

    def scalar(self, statement):  # noqa: ANN001, ARG002
        return None

    def scalars(self, statement):  # noqa: ANN001, ARG002
        return SimpleNamespace(all=lambda: [])


def test_function_materializes_inline_datatable_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = Project(id=uuid.uuid4(), tenant_id=uuid.uuid4(), name="Audit")
    function = Function(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Shape claims",
        source_code="def run(context):\n    return {'outputs': []}\n",
    )
    datatable = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Shaped claims",
        pg_table_name=f"data_{uuid.uuid4().hex}",
        columns=[{"name": "claim_id", "type": "TEXT"}],
        row_count=1,
    )
    captured: dict[str, object] = {}

    def fake_create_table_from_dataframe(
        session,
        project_id,
        display_name,
        df,
        source_filename="",
        **kwargs,
    ):  # noqa: ANN001
        captured["project_id"] = project_id
        captured["display_name"] = display_name
        captured["rows"] = df.to_dict(orient="records")
        captured["source_filename"] = source_filename
        captured["materialization_context"] = kwargs["materialization_context"]
        return datatable

    monkeypatch.setattr(
        _function_materialize,
        "create_table_from_dataframe",
        fake_create_table_from_dataframe,
    )

    manifest = _materialize_inline_outputs(
        _MaterializeSession(),
        project,
        function,
        SimpleNamespace(node_type="function_run"),
        SimpleNamespace(
            id=uuid.uuid4(),
            run_id=uuid.uuid4(),
            project_id=project.id,
            definition_id=uuid.uuid4(),
            node_key="shape_claims",
        ),
        {
            "outputs": [
                {
                    "asset_kind": AssetKind.DATATABLE.value,
                    "asset_id": None,
                    "role": "shaped_claims",
                    "display_name": "Shaped claims",
                    "rows": [{"claim_id": "C-001"}],
                }
            ]
        },
    )

    assert manifest["outputs"] == [
        {
            "asset_kind": AssetKind.DATATABLE.value,
            "role": "shaped_claims",
            "display_name": "Shaped claims",
            "asset_id": str(datatable.id),
            "row_count": 1,
            "preview_columns": ["claim_id"],
            "preview_rows": [{"claim_id": "C-001"}],
            "preview_truncated": False,
        }
    ]
    assert captured["project_id"] == project.id
    assert captured["rows"] == [{"claim_id": "C-001"}]
    assert captured["source_filename"] == "shape_claims.json"
    context = captured["materialization_context"]
    assert isinstance(context, dict)
    assert context["managed_pipeline_node_key"] == "shape_claims"
    assert context["function_id"] == str(function.id)
    assert context["function_name"] == "Shape claims"


def test_function_materializes_inline_document_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.workers import runtime as worker_runtime

    project = Project(id=uuid.uuid4(), tenant_id=uuid.uuid4(), name="Audit")
    function = Function(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Split bundle",
        source_code="def run(context):\n    return {'outputs': []}\n",
    )
    document_id = uuid.uuid4()
    captured: dict[str, object] = {}

    class FakePipeline:
        async def process_file(self, **kwargs):  # noqa: ANN003
            captured.update(kwargs)
            return SimpleNamespace(
                asset_kind=AssetKind.DOCUMENT.value,
                document_id=document_id,
                status="processed",
                chunk_count=2,
            )

    monkeypatch.setattr(worker_runtime, "get_pipeline", lambda _factory: FakePipeline())

    manifest = _materialize_inline_outputs(
        _MaterializeSession(),
        project,
        function,
        SimpleNamespace(node_type="function_run"),
        SimpleNamespace(
            id=uuid.uuid4(),
            run_id=uuid.uuid4(),
            definition_id=uuid.uuid4(),
            node_key="split_pages",
        ),
        {
            "outputs": [
                {
                    "asset_kind": AssetKind.DOCUMENT.value,
                    "asset_id": None,
                    "role": "web_page",
                    "display_name": "St Mary Parish",
                    "filename": "st-mary.html",
                    "source_path": "../unrelated-document.html",
                    "content_type": "text/html",
                    "content_base64": b64encode(b"<html>Parish page</html>").decode("ascii"),
                    "metadata": {
                        "source": "spoofed",
                        "function_id": "spoofed",
                        "page_url": "https://example.test/st-mary",
                    },
                }
            ]
        },
    )

    assert manifest["outputs"] == [
        {
            "asset_kind": AssetKind.DOCUMENT.value,
            "role": "web_page",
            "display_name": "St Mary Parish",
            "filename": "st-mary.html",
            "content_type": "text/html",
            "asset_id": str(document_id),
            "mime_type": "text/html",
            "chunk_count": 2,
            "ingest_status": "processed",
        }
    ]
    assert captured["data"] == b"<html>Parish page</html>"
    assert captured["mime_type"] == "text/html"
    assert captured["project_id"] == project.id
    assert captured["title"] == "St Mary Parish"
    assert captured["filename"].endswith(":0:unrelated-document.html")
    assert captured["extra_metadata"]["source"] == "function_document_output"
    assert captured["extra_metadata"]["function_id"] == str(function.id)
    assert captured["extra_metadata"]["page_url"] == "https://example.test/st-mary"


def test_function_inline_datatable_output_requires_columns_for_empty_rows() -> None:
    project = Project(id=uuid.uuid4(), tenant_id=uuid.uuid4(), name="Audit")
    function = Function(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Shape claims",
        source_code="def run(context):\n    return {'outputs': []}\n",
    )

    with pytest.raises(ManagedPipelineValidationError, match="columns is required"):
        _materialize_inline_outputs(
            _MaterializeSession(),
            project,
            function,
            SimpleNamespace(node_type="function_run"),
            SimpleNamespace(
                id=uuid.uuid4(),
                run_id=uuid.uuid4(),
                definition_id=uuid.uuid4(),
                node_key="shape_claims",
            ),
            {
                "outputs": [
                    {
                        "asset_kind": AssetKind.DATATABLE.value,
                        "asset_id": None,
                        "rows": [],
                    }
                ]
            },
        )


def test_function_subprocess_receives_settings_and_inputs_context() -> None:
    function = Function(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        name="Configured function",
        source_code=(
            "def run(context):\n"
            "    settings = context['settings']\n"
            "    inputs = context['inputs']\n"
            "    return {'outputs': [{\n"
            "        'asset_kind': 'primitive_asset_bundle',\n"
            "        'asset_id': None,\n"
            "        'role': settings['report_type'],\n"
            "        'display_name': inputs[0]['display_name'],\n"
            "    }]}\n"
        ),
    )
    context = {
        "settings": {"report_type": "quarterly_audit"},
        "inputs": [
            {
                "upstream_node_key": "snowflake_claims",
                "asset_kind": "datatable",
                "asset_id": str(uuid.uuid4()),
                "display_name": "Claims extract",
            }
        ],
        "run": {
            "run_node_id": str(uuid.uuid4()),
            "node_key": "compile_report",
            "project_id": str(function.project_id),
            "tenant_id": str(function.tenant_id),
            "actor_id": None,
        },
    }

    manifest = _execute_function_subprocess(
        function,
        context,
        _allowed_import_roots([]),
    )

    assert manifest["outputs"] == [
        {
            "asset_kind": "primitive_asset_bundle",
            "asset_id": None,
            "role": "quarterly_audit",
            "display_name": "Claims extract",
        }
    ]


def test_function_settings_validate_against_generated_schema() -> None:
    function = Function(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        name="Configured function",
        source_code="def run(context):\n    return {'outputs': []}\n",
        settings_schema={
            "type": "object",
            "required": ["report_type"],
            "properties": {
                "report_type": {"type": "string"},
                "threshold": {"type": "number"},
            },
            "additionalProperties": False,
        },
    )

    assert validate_function_settings(
        function,
        {"report_type": "quarterly_audit", "threshold": 0.8},
    ) == {"report_type": "quarterly_audit", "threshold": 0.8}

    with pytest.raises(
        ManagedPipelineValidationError,
        match="'report_type' is a required property",
    ):
        validate_function_settings(function, {"threshold": 0.8})

    with pytest.raises(
        ManagedPipelineValidationError,
        match="Additional properties are not allowed",
    ):
        validate_function_settings(
            function,
            {"report_type": "quarterly_audit", "unexpected": True},
        )


def test_document_inputs_read_storage_in_the_project_scope_without_an_ambient_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A scheduled run has no actor and so no ambient tenant scope; tenant-
    prefixed storage refused every read and the node failed "unavailable"."""
    from backend.core.middleware.tenant_context import get_tenant_id

    project = Project(id=uuid.uuid4(), tenant_id=uuid.uuid4(), name="Leads")
    document = Document(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Gmail thread",
        source_path="thread.txt",
        mime_type="text/plain",
        chunk_count=1,
        processing_status="complete",
        original_blob_key="documents/thread.txt",
        kind="text",
    )
    scopes: list[object] = []

    class FakeSession:
        def get(self, model, key):  # noqa: ANN001
            return document

    class FakeStorage:
        def get(self, key):  # noqa: ANN001
            scopes.append(get_tenant_id())
            return b"alert"

    monkeypatch.setattr(_function_inputs_module, "get_object_storage", lambda: FakeStorage())
    assert get_tenant_id() is None

    _function_inputs(
        FakeSession(),
        project,
        SimpleNamespace(
            config={
                "static_input_assets": [
                    {"asset_kind": AssetKind.DOCUMENT.value, "asset_id": str(document.id)}
                ]
            },
            dependencies=[],
        ),
        {},
    )

    assert scopes == [project.tenant_id]
    assert get_tenant_id() is None


def test_a_reprocess_run_gives_the_function_every_connector_document(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The sync that feeds a reprocess run usually changed nothing; the function
    must still see the connector's whole history, not an empty input."""
    from backend.models.connectors.configs import ConnectorConfig

    project = Project(id=uuid.uuid4(), tenant_id=uuid.uuid4(), name="Leads")
    connector = ConnectorConfig(
        id=uuid.uuid4(), tenant_id=project.tenant_id, project_id=project.id, name="Gmail"
    )
    documents = {
        doc_id: Document(
            id=doc_id,
            tenant_id=project.tenant_id,
            project_id=project.id,
            title=f"thread {n}",
            source_path=f"{n}.txt",
            mime_type="text/plain",
            chunk_count=1,
            processing_status="complete",
            original_blob_key=f"documents/{n}.txt",
            kind="text",
            connector_config_id=connector.id,
        )
        for n, doc_id in enumerate([uuid.uuid4(), uuid.uuid4()])
    }

    class FakeSession:
        def get(self, model, key):  # noqa: ANN001
            return connector if model is ConnectorConfig else documents[key]

        def exec(self, _stmt):  # noqa: ANN001
            return SimpleNamespace(all=lambda: list(documents))

    class FakeStorage:
        def get(self, key):  # noqa: ANN001
            return key.encode()

    monkeypatch.setattr(_function_inputs_module, "get_object_storage", lambda: FakeStorage())
    sync = SimpleNamespace(
        output_assets=[{"asset_kind": "ingestion_job", "connector_id": str(connector.id)}]
    )
    node = SimpleNamespace(config={}, dependencies=[{"node_key": "gmail"}])

    changed_only = _function_inputs(FakeSession(), project, node, {"gmail": sync})
    everything = _function_inputs(
        FakeSession(), project, node, {"gmail": sync}, all_connector_documents=True
    )

    assert [i["asset_kind"] for i in changed_only] == ["ingestion_job"]
    docs = [i for i in everything if i["asset_kind"] == AssetKind.DOCUMENT.value]
    assert {i["asset_id"] for i in docs} == {str(d) for d in documents}
    assert all(i["upstream_node_key"] == "gmail" and i["content_base64"] for i in docs)
