"""Model-derived progress enters pipeline state only after its original floor."""

import uuid

import pytest

from backend.models.modeling.lifecycle import ModelRun
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines import model_training_runtime
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.runtime.snapshot_access import (
    capture_snapshot,
    require_snapshot_reference,
)
from backend.modules.managed_pipelines.runtime.snapshot_capture import input_snapshot
from backend.tests.integration.access.test_model_snapshot_access import model_case
from backend.tests.integration.access.test_model_snapshot_access import storage as storage
from backend.tests.integration.tabular.test_governed_table_reader import (
    access_fixture as access_fixture,
)
from backend.tests.integration.tabular.test_governed_table_reader import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.tabular.test_governed_table_reader import (
    native_storage as native_storage,
)
from backend.tests.integration.tabular.test_governed_table_reader import world as world
from backend.tests.support.pipeline_writebacks import _persist_notification_run

pytestmark = pytest.mark.integration


def test_progress_snapshot_retains_the_model_input_rows(world, monkeypatch):
    w = world
    w.grant(w.f.first, w.f.second)
    with model_case(w, monkeypatch) as case:
        with w.as_viewer() as reader:
            session = reader.session
            project = session.get(Project, w.f.project)
            node = _persist_notification_run(session, project, config={})
            original = capture_snapshot(
                session,
                project,
                node,
                {"input_node": str(node.id)},
                actor_id=project.owner_id,
                sources=[{"asset_kind": "model", "asset_id": str(case.model)}],
                parents=[],
                purpose="input",
            )
            run = session.get(ModelRun, case.run)
            model_training_runtime._progress(session, node, "training", run)
            sealed = input_snapshot(session, project, node, project.owner_id)
            assert sealed != {"snapshot": original["snapshot_access"]}
            manifest = require_snapshot_reference(
                session, project.id, node.run_id, sealed, operation="read"
            )
            assert {str(w.first), str(w.second)} <= set(manifest["table_read_tuples"])
            assert manifest["sources"][0]["model_subject"] == {"kind": "run", "id": str(run.id)}
            pipeline_id = node.run_id
            session.commit()
        w.grant()
        with w.as_viewer() as reader:
            with pytest.raises(ManagedPipelineValidationError, match="cannot read"):
                require_snapshot_reference(
                    reader.session, w.f.project, pipeline_id, sealed, operation="read"
                )


def test_inference_snapshot_rechecks_original_inputs(world, monkeypatch):
    from backend.models.modeling.serving import ModelInferenceRequest
    from backend.modules.assets import AssetKind
    from backend.modules.modeling import inference
    from backend.modules.modeling.serving_intents import require_serving_intent
    from backend.modules.permissions.data_access.operation_requirements import set_rule_operations
    from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
    from backend.tests.integration.access.test_model_serving_access import _admit, _provider
    from backend.tests.support.guest_access import define_dimension, owner_role
    from backend.tests.support.model_serving_access import serving_case

    w = world
    w.grant(w.f.first, w.f.second)
    with serving_case(w, monkeypatch) as case:
        _provider(monkeypatch, case)
        request_id = _admit(w, case)
        with w.as_viewer():
            inference.execute_inference(request_id)
        with w.as_viewer() as reader:
            session = reader.session
            project = session.get(Project, w.f.project)
            node = _persist_notification_run(session, project, config={})
            request = session.get(ModelInferenceRequest, request_id)
            evidence = require_serving_intent(session, request)
            asset = capture_snapshot(
                session,
                project,
                node,
                {"asset_kind": "primitive_asset_bundle", "rows": [{"score": 10}]},
                actor_id=project.owner_id,
                sources=[
                    {
                        "asset_kind": "model",
                        "asset_id": str(case.model),
                        "model_subject": {"kind": "inference", "id": str(request_id)},
                    }
                ],
                parents=[],
                table_read_tuples=evidence["read_tuples"],
                table_export_tuples=evidence["export_tuples"],
            )
            reference = {"snapshot": asset["snapshot_access"]}
            require_snapshot_reference(
                session, project.id, node.run_id, reference, operation="read"
            )
            pipeline_id = node.run_id
            session.commit()
        with w.as_viewer() as writer:
            project = writer.session.get(Project, w.f.project)
            defined = define_dimension(writer.session, project, "inference-export", ["permitted"])
            restriction = AccessRequirements(
                frozenset(
                    {ScopeRequirement(defined.dimension, frozenset({defined.keys["permitted"]}))}
                )
            )
            with owner_role(writer.session):
                set_rule_operations(
                    writer.session,
                    w.f.project,
                    AssetKind.DATATABLE,
                    w.table_id,
                    uuid.uuid4(),
                    frozenset({"export"}),
                    restriction,
                    {},
                )
            writer.session.commit()
        with w.as_viewer() as reader:
            require_snapshot_reference(
                reader.session, w.f.project, pipeline_id, reference, operation="read"
            )
            with pytest.raises(ManagedPipelineValidationError):
                require_snapshot_reference(
                    reader.session, w.f.project, pipeline_id, reference, operation="export"
                )
        w.grant()
        with w.as_viewer() as reader, pytest.raises(ManagedPipelineValidationError):
            require_snapshot_reference(
                reader.session, w.f.project, pipeline_id, reference, operation="read"
            )


def test_action_source_carries_its_inference_input_evidence(world, monkeypatch):
    from sqlmodel import Session

    from backend.models.knowledge.ontology_operations import OntologyOperationRun
    from backend.modules.managed_pipelines.ontology_action_source import action_rows
    from backend.modules.modeling import inference
    from backend.tests.integration.access.test_model_operation_access import operation_case
    from backend.tests.integration.access.test_model_serving_access import _admit, _provider
    from backend.tests.support.model_serving_access import serving_case

    w = world
    w.grant(w.f.first, w.f.second)
    with serving_case(w, monkeypatch) as case, operation_case(w, case) as ids:
        run_id, _, _ = ids
        _provider(monkeypatch, case)
        request_id = _admit(w, case, key=f"ontology-operation:{run_id}", operation_run_id=run_id)
        with w.as_viewer():
            response = inference.execute_inference(request_id)
        with Session(w.owner_engine) as owner:
            run = owner.get(OntologyOperationRun, run_id)
            run.status = "succeeded"
            run.result = {"prediction": response.predictions[0]}
            owner.add(run)
            owner.commit()
        with w.as_viewer() as reader:
            session = reader.session
            project = session.get(Project, w.f.project)
            rows, sources, reads, exports = action_rows(
                session, project, uuid.UUID(case.user.user_id), {}, limit=100
            )
            assert any(row["id"] == str(run_id) for row in rows)
            assert any(
                source.get("model_subject") == {"kind": "inference", "id": str(request_id)}
                for source in sources
            )
            assert reads
            node = _persist_notification_run(session, project, config={})
            asset = capture_snapshot(
                session,
                project,
                node,
                {"asset_kind": "primitive_asset_bundle", "rows": rows},
                actor_id=uuid.UUID(case.user.user_id),
                sources=sources,
                parents=[],
                table_read_tuples=reads,
                table_export_tuples=exports,
            )
            reference = {"snapshot": asset["snapshot_access"]}
            require_snapshot_reference(
                session, project.id, node.run_id, reference, operation="read"
            )
            pipeline_id = node.run_id
            session.commit()
        w.grant()
        with w.as_viewer() as reader, pytest.raises(ManagedPipelineValidationError):
            require_snapshot_reference(
                reader.session, w.f.project, pipeline_id, reference, operation="read"
            )
