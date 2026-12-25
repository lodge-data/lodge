"""Action functions publish their tables with the same atomic outcome as effects."""

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.ontology.operations import (
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.permissions.data_access.operation_requirements import denied_operations
from backend.modules.permissions.data_access.record_admission import visible_ids
from backend.tests.integration.access.test_operation_runs_access import member as member
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    restrict_operation,
)
from backend.tests.unit.network.test_operation_function_graph_evaluation import _seed_graph

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def storage(monkeypatch, tmp_path):
    backend = LocalFilesystemBackend(tmp_path / "objects")
    monkeypatch.setattr("backend.core.tables.storage.parquet._get_backend", lambda: backend)
    monkeypatch.setattr("backend.config.settings.new_table_storage_format", "native")


@pytest.mark.parametrize("source_changes", [False, True])
def test_temporal_source_table_restrictions_follow_action_and_output(
    db_session, project, admin_user, member, monkeypatch, source_changes
):
    from datetime import datetime, timezone
    from types import SimpleNamespace

    import pandas as pd
    from sqlalchemy.exc import DBAPIError

    from backend.api.ontology.operations_context import (
        _run_reads_with_context,
        graph_snapshot_readable,
    )
    from backend.core.auth.api_key_origin import api_key_origin_scope
    from backend.core.authz.resolver import resolve_project_authz
    from backend.core.tables.ingestion.core import create_table_from_dataframe
    from backend.models.access.api_keys import ApiKey
    from backend.models.assets.edges import AssetEdge
    from backend.models.tables.tabular_ontology import TabularOntologyMapping
    from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
    from backend.modules.managed_pipelines.ontology_action_source import action_rows
    from backend.modules.managed_pipelines.runtime.snapshot_access import (
        capture_snapshot,
        require_output_snapshot,
    )
    from backend.modules.ontology.operations import function_tables
    from backend.modules.ontology.timeseries.snapshot import (
        EntityTimeSeriesSnapshot,
        TimeSeriesSnapshotValue,
    )
    from backend.tests.support.guest_access import owner_role, restrict_record
    from backend.tests.support.pipeline_writebacks import _persist_notification_run

    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        study, parameter, _, function = _seed_graph(db_session, project)
        source = create_table_from_dataframe(
            db_session,
            project.id,
            "Restricted timeline",
            pd.DataFrame([{"day": "2026-11-01", "amount": 12.5}]),
        )
        mapping = TabularOntologyMapping(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=source.id,
            version=1,
            status="active",
            name="Timeline",
            schema_fingerprint="fixture",
            mapping_config={"entity_type": "engineering_parameter", "aggregation": "time_series"},
        )
        db_session.add(mapping)
        db_session.flush()
        keys = define_dimension(db_session, project, "timeline-source", ["cleared", "exporter"])
        restrict_record(db_session, keys, "data_tables", source.id, "cleared")
        restrict_operation(db_session, keys, "datatable", source.id, "export", "exporter")
        grant_principal(db_session, keys, AccessPrincipal("user", str(admin_user.id)), "cleared")
        ref = SimpleNamespace(
            datatable_id=source.id,
            mapping_id=mapping.id,
            property_name="value",
            timestamp_column="day",
            value_column="amount",
            identity_filter={},
        )
        now = datetime.now(timezone.utc)

        def read_snapshot(_session, *, captured_refs, before_refs_read, **_kwargs):
            refs = {parameter.id: [ref]}
            before_refs_read(refs)
            captured_refs.update(refs)
            return [
                EntityTimeSeriesSnapshot(
                    entity_id=parameter.id,
                    as_of=now,
                    values=[
                        TimeSeriesSnapshotValue(
                            property_name="value",
                            value_type="number",
                            value=12.5,
                            observed_at=now,
                            first_observed_at=now,
                            last_observed_at=now,
                            has_open_ended_interval=False,
                            source_count=1,
                        )
                    ],
                )
            ]

        monkeypatch.setattr(
            "backend.modules.ontology.operations.function_graph_timeseries.read_entities_timeseries_snapshot",
            read_snapshot,
        )
        operation = create_operation_type(
            db_session,
            project=project,
            name="temporal_scenario",
            display_name="Temporal scenario",
            target_entity_type="decision_study",
            approval_policy={"requires_approval": False, "allow_auto_execute": True},
            execution_adapter="function",
            adapter_config={
                "function_id": str(function.id),
                "save_tables": True,
                "graph_snapshot": {
                    "relationship_types": ["depends_on"],
                    "max_hops": 1,
                    "timeseries_property_fields": {"engineering_parameter": ["value"]},
                },
            },
            actor_id=admin_user.id,
        )
        monkeypatch.setattr(
            "backend.modules.managed_pipelines.function_runtime.preview_function_source",
            lambda *_args, **_kwargs: {
                "outputs": [{"asset_kind": "datatable", "rows": [{"value": 12.5}]}]
            },
        )
        run = create_operation_run(
            db_session,
            operation_type=operation,
            target_entity=study,
            parameters={},
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
        if source_changes:
            create = function_tables.create_table_from_dataframe

            def restrict_then_create(*args, **kwargs):
                with owner_role(db_session):
                    db_session.execute(
                        text(
                            "UPDATE data_tables SET columns=columns::jsonb || "
                            '\'[{"name":"__lodge_access_sources","type":"TEXT"}]\'::jsonb '
                            "WHERE id=:id"
                        ),
                        {"id": source.id},
                    )
                return create(*args, **kwargs)

            monkeypatch.setattr(
                function_tables, "create_table_from_dataframe", restrict_then_create
            )
            with pytest.raises(DBAPIError, match="temporal source evidence"):
                execute_operation_run(
                    db_session,
                    run=run,
                    actor_id=admin_user.id,
                    caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
                )
            assert not db_session.exec(
                select(DataTable).where(DataTable.producer_ref == str(run.id))
            ).all()
            return
        execute_operation_run(
            db_session,
            run=run,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
        table_id = uuid.UUID(run.result["result"]["outputs"][0]["asset_id"])
        assert (
            db_session.exec(
                select(AssetEdge).where(
                    AssetEdge.upstream_id == source.id,
                    AssetEdge.downstream_id == run.id,
                    AssetEdge.edge_type == "consumed_by",
                )
            ).first()
            is not None
        )
        with principal_scope(AccessPrincipal("user", str(member.id))):
            assert not visible_ids(db_session, project.id, AssetKind.DATATABLE, [table_id])
            assert not graph_snapshot_readable(db_session, run)
            capabilities = resolve_project_authz(db_session, project.id, member).capabilities
            run.error = "private source value"
            (redacted,) = _run_reads_with_context(
                db_session, [run], caller_capabilities=capabilities
            )
            assert redacted.result_withheld and redacted.result == {}
            assert "private source value" not in redacted.error
            assert redacted.source_refs_withheld
            run.error = None
            with pytest.raises(ManagedPipelineValidationError, match="complete content"):
                action_rows(db_session, project, member.id, {}, limit=1000)
            grant_principal(db_session, keys, AccessPrincipal("user", str(member.id)), "cleared")
            original_result, original_status = run.result, run.status
            run.status, run.result, run.error = "failed", {}, "private source value"
            with db_session.no_autoflush:
                (failure,) = _run_reads_with_context(
                    db_session, [run], caller_capabilities=capabilities
                )
            assert failure.result_withheld and "private source value" not in failure.error
            run.result, run.status, run.error = original_result, original_status, None
            assert visible_ids(db_session, project.id, AssetKind.DATATABLE, [table_id]) == {
                table_id
            }
            assert graph_snapshot_readable(db_session, run)
            assert table_id in denied_operations(
                db_session, project.id, AssetKind.DATATABLE, [table_id], "export"
            )
            with pytest.raises(ManagedPipelineValidationError, match="complete content"):
                action_rows(db_session, project, member.id, {}, limit=1000)
            grant_principal(db_session, keys, AccessPrincipal("user", str(member.id)), "exporter")
            _rows, sources, _reads, _exports = action_rows(
                db_session, project, member.id, {}, limit=1000
            )
            assert any(item.get("asset_id") == str(source.id) for item in sources)
            with owner_role(db_session):
                key = ApiKey(
                    tenant_id=project.tenant_id,
                    user_id=member.id,
                    created_by=member.id,
                    name="Action reader",
                    key_prefix="test",
                    key_hash=uuid.uuid4().hex * 2,
                    scopes=["read:entities"],
                    project_ids=[str(project.id)],
                )
                db_session.add(key)
                db_session.flush()
                key_id = key.id
            with api_key_origin_scope([str(key_id)]):
                assert not graph_snapshot_readable(db_session, run)
                with pytest.raises(ManagedPipelineValidationError):
                    action_rows(db_session, project, member.id, {}, limit=1000)
                from backend.modules.ontology.operations.authority import run_effect_scope
                from backend.modules.ontology.operations.function_graph_snapshot import (
                    graph_snapshot_input,
                )

                with (
                    run_effect_scope(db_session, run),
                    pytest.raises(OperationValidationError, match="temporal sources"),
                ):
                    graph_snapshot_input(
                        db_session,
                        run=run,
                        target=study,
                        config=operation.adapter_config["graph_snapshot"],
                    )
                with owner_role(db_session):
                    key.scopes = ["read:entities", "read:documents"]
                    db_session.add(key)
                    db_session.flush()
                assert graph_snapshot_readable(db_session, run)
                _rows, sources, read_tuples, export_tuples = action_rows(
                    db_session, project, member.id, {}, limit=1000
                )
                node = _persist_notification_run(db_session, project, config={})
                sources.append(
                    {
                        "asset_kind": "workflow_automation",
                        "asset_id": str(node.definition_id),
                        "action_history": True,
                        "origin_api_keys": [str(key_id)],
                    }
                )
                asset = capture_snapshot(
                    db_session,
                    project,
                    node,
                    {"rows": [{"id": str(run.id)}]},
                    actor_id=member.id,
                    sources=sources,
                    parents=[],
                    table_read_tuples=read_tuples,
                    table_export_tuples=export_tuples,
                )
                require_output_snapshot(db_session, node, asset, operation="read")
                with owner_role(db_session):
                    db_session.execute(
                        text(
                            "UPDATE api_keys SET scopes='[\"read:entities\"]'::jsonb WHERE id=:id"
                        ),
                        {"id": key_id},
                    )
                with pytest.raises(ManagedPipelineValidationError, match="API key"):
                    require_output_snapshot(db_session, node, asset, operation="read")
            original = run.result
            old_index = dict(original["graph_snapshot_index"])
            old_index.pop("timeseries_sources")
            run.result = {**original, "graph_snapshot_index": old_index}
            assert not graph_snapshot_readable(db_session, run)
            run.result = original
