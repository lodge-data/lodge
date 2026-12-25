"""Action functions publish their tables with the same atomic outcome as effects."""

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.tables.duckdb.storage import read_datatable_arrow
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
    restrict_entity,
    restrict_operation,
)
from backend.tests.unit.network.test_operation_function_graph_evaluation import _seed_graph

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def storage(monkeypatch, tmp_path):
    backend = LocalFilesystemBackend(tmp_path / "objects")
    monkeypatch.setattr("backend.core.tables.storage.parquet._get_backend", lambda: backend)
    monkeypatch.setattr("backend.config.settings.new_table_storage_format", "native")


def test_action_publishes_complete_table_and_provenance(
    db_session, project, admin_user, member, monkeypatch
):
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        study, parameter, _, function = _seed_graph(db_session, project)
        keys = define_dimension(db_session, project, "scenario-security", ["reader", "exporter"])
        restrict_entity(db_session, keys, parameter.id, "reader")
        restrict_operation(db_session, keys, "entity", parameter.id, "export", "exporter")
        grant_principal(db_session, keys, AccessPrincipal("user", str(admin_user.id)), "reader")
        operation = create_operation_type(
            db_session,
            project=project,
            name="save_scenario",
            display_name="Save scenario",
            target_entity_type="decision_study",
            approval_policy={"requires_approval": False, "allow_auto_execute": True},
            execution_adapter="function",
            adapter_config={
                "function_id": str(function.id),
                "save_tables": True,
                "graph_snapshot": {"relationship_types": ["depends_on"], "max_hops": 1},
            },
            actor_id=admin_user.id,
        )
        value = "x" * 300_000

        def evaluate(_session, **kwargs):
            assert kwargs["dry_run"] is False
            return {
                "outputs": [
                    {
                        "asset_kind": "datatable",
                        "display_name": "Scenario",
                        "rows": [
                            {"value": value, "count": 9007199254740993},
                            {"value": None, "count": None},
                        ],
                    }
                ]
            }

        monkeypatch.setattr(
            "backend.modules.managed_pipelines.function_runtime.preview_function_source", evaluate
        )
        run = create_operation_run(
            db_session,
            operation_type=operation,
            target_entity=study,
            parameters={},
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
        execute_operation_run(
            db_session,
            run=run,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
        assert run.status == "succeeded"
        output = run.result["result"]["outputs"][0]
        table = db_session.get(DataTable, uuid.UUID(output["asset_id"]))
        assert table is not None and table.producer_ref == str(run.id)
        actual = read_datatable_arrow(db_session, table)
        assert actual.column("value").to_pylist() == [value, None]
        assert actual.column("count").to_pylist() == [9007199254740993, None]
        assert "rows" not in output
        table_id = table.id
        with principal_scope(AccessPrincipal("user", str(member.id))):
            assert not visible_ids(db_session, project.id, AssetKind.DATATABLE, [table_id])
            grant_principal(db_session, keys, AccessPrincipal("user", str(member.id)), "reader")
            assert visible_ids(db_session, project.id, AssetKind.DATATABLE, [table_id]) == {
                table_id
            }
            assert table_id in denied_operations(
                db_session, project.id, AssetKind.DATATABLE, [table_id], "export"
            )
            grant_principal(db_session, keys, AccessPrincipal("user", str(member.id)), "exporter")
            assert not denied_operations(
                db_session, project.id, AssetKind.DATATABLE, [table_id], "export"
            )


def test_bad_second_table_rolls_back_the_first_and_the_action_effect(
    db_session, project, admin_user, monkeypatch
):
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        study, _, _, function = _seed_graph(db_session, project)
        operation = create_operation_type(
            db_session,
            project=project,
            name="atomic_scenario",
            display_name="Atomic scenario",
            target_entity_type="decision_study",
            approval_policy={"requires_approval": False, "allow_auto_execute": True},
            execution_adapter="function",
            adapter_config={"function_id": str(function.id), "save_tables": True},
            effect_schema={
                "version": 1,
                "effects": [{"kind": "update_target_properties", "properties": {"saved": True}}],
            },
            actor_id=admin_user.id,
        )
        monkeypatch.setattr(
            "backend.modules.managed_pipelines.function_runtime.preview_function_source",
            lambda *_args, **_kwargs: {
                "outputs": [
                    {"asset_kind": "datatable", "rows": [{"value": 1}]},
                    {"asset_kind": "datatable", "columns": ["value"], "rows": [{"extra": 2}]},
                ]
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
        with pytest.raises(OperationValidationError, match="columns omits returned fields"):
            execute_operation_run(
                db_session,
                run=run,
                actor_id=admin_user.id,
                caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
            )
        assert run.status == "failed"
        assert study.properties == {}
        assert not db_session.exec(
            select(DataTable).where(DataTable.producer_ref == str(run.id))
        ).all()


@pytest.mark.parametrize(
    "rows, columns, message",
    [
        ([{"value": 1}], ["value", "value"], "duplicate"),
        ([{"__lodge_access_tuple": "other"}], None, "reserved"),
        ([{"value": {"nested": 1}}], None, "scalar"),
        ([{"value": 9007199254740993}, {"value": 1.5}], None, "exactly"),
    ],
)
def test_action_table_rejects_values_that_would_be_corrupted(rows, columns, message):
    from backend.modules.ontology.operations.function_tables import _table_frame

    with pytest.raises(OperationValidationError, match=message):
        _table_frame(rows, columns, index=0)


def test_action_cannot_mistake_existing_table_for_a_new_output():
    from backend.modules.ontology.operations.function_tables import split_table_outputs

    with pytest.raises(OperationValidationError, match="existing table"):
        split_table_outputs(
            {"save_tables": True},
            {"outputs": [{"asset_kind": "datatable", "asset_id": str(uuid.uuid4()), "rows": []}]},
        )


def test_action_table_preserves_empty_records():
    from backend.modules.ontology.operations.function_tables import _table_frame

    assert len(_table_frame([{}, {}], None, index=0)) == 2


@pytest.mark.parametrize("revoke_during_write", [False, True])
def test_action_api_key_needs_table_write_scope(
    db_session, project, admin_user, monkeypatch, revoke_during_write
):
    from backend.core.auth.api_key_origin import api_key_origin_scope
    from backend.models.access.api_keys import ApiKey
    from backend.modules.api_keys.merge_grant import keys_without_scope
    from backend.modules.ontology.operations import function_tables
    from backend.tests.support.guest_access import owner_role

    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        study, _, _, function = _seed_graph(db_session, project)
        operation = create_operation_type(
            db_session,
            project=project,
            name="scoped_scenario",
            display_name="Scoped scenario",
            target_entity_type="decision_study",
            approval_policy={"requires_approval": False, "allow_auto_execute": True},
            execution_adapter="function",
            adapter_config={"function_id": str(function.id), "save_tables": True},
            actor_id=admin_user.id,
        )
        with owner_role(db_session):
            key = ApiKey(
                tenant_id=project.tenant_id,
                user_id=admin_user.id,
                created_by=admin_user.id,
                name="Action key",
                key_prefix="test",
                key_hash=uuid.uuid4().hex * 2,
                scopes=["write:entities", "write:documents"],
                project_ids=[str(project.id)],
            )
            db_session.add(key)
            db_session.flush()
            key_id = key.id
            assert not keys_without_scope(
                db_session,
                [key_id],
                "write:documents",
                project_id=project.id,
                tenant_id=project.tenant_id,
            )
            assert keys_without_scope(
                db_session, [key_id], "write:documents", project_id=project.id, tenant_id=None
            ) == [str(key_id)]
            if not revoke_during_write:
                key.scopes = ["write:entities"]
                db_session.add(key)
                db_session.flush()
        if revoke_during_write:
            create = function_tables.create_table_from_dataframe

            def create_then_revoke(*args, **kwargs):
                table = create(*args, **kwargs)
                with owner_role(db_session):
                    db_session.execute(
                        text(
                            "UPDATE api_keys SET scopes='[\"write:entities\"]'::jsonb WHERE id=:id"
                        ),
                        {"id": key_id},
                    )
                return table

            monkeypatch.setattr(function_tables, "create_table_from_dataframe", create_then_revoke)
        monkeypatch.setattr(
            "backend.modules.managed_pipelines.function_runtime.preview_function_source",
            lambda *_args, **_kwargs: {
                "outputs": [{"asset_kind": "datatable", "rows": [{"x": 1}]}]
            },
        )
        with api_key_origin_scope([str(key_id)]):
            run = create_operation_run(
                db_session,
                operation_type=operation,
                target_entity=study,
                parameters={},
                actor_id=admin_user.id,
                caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
            )
            with pytest.raises(OperationValidationError, match="API key cannot create"):
                execute_operation_run(
                    db_session,
                    run=run,
                    actor_id=admin_user.id,
                    caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
                )
        assert not db_session.exec(
            select(DataTable).where(DataTable.producer_ref == str(run.id))
        ).all()


def test_action_table_stays_on_its_project_branch(db_session, project, admin_user, monkeypatch):
    from backend.core.ontology.branch_scope import project_branch_scope
    from backend.core.tables.ingestion.branching import visible_table_or_none
    from backend.tests.unit.operations.test_operation_input_snapshot_store import _branch

    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        study, _, _, function = _seed_graph(db_session, project)
        operation = create_operation_type(
            db_session,
            project=project,
            name="branch_scenario",
            display_name="Branch scenario",
            target_entity_type="decision_study",
            approval_policy={"requires_approval": False, "allow_auto_execute": True},
            execution_adapter="function",
            adapter_config={"function_id": str(function.id), "save_tables": True},
            actor_id=admin_user.id,
        )
        branch = _branch(db_session, project, "Scenario branch")
        monkeypatch.setattr(
            "backend.modules.managed_pipelines.function_runtime.preview_function_source",
            lambda *_args, **_kwargs: {
                "outputs": [{"asset_kind": "datatable", "rows": [{"value": 1}]}]
            },
        )
        with project_branch_scope(branch.id):
            run = create_operation_run(
                db_session,
                operation_type=operation,
                target_entity=study,
                parameters={},
                actor_id=admin_user.id,
                caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
            )
            execute_operation_run(
                db_session,
                run=run,
                actor_id=admin_user.id,
                caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
            )
            table_id = uuid.UUID(run.result["result"]["outputs"][0]["asset_id"])
            table = db_session.get(DataTable, table_id)
            assert table.project_branch_id == branch.id
            assert visible_table_or_none(db_session, table_id) is not None
        with project_branch_scope(None):
            assert visible_table_or_none(db_session, table_id) is None
