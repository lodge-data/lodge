"""Historical query selection and aggregate caches cannot shed their source proof."""

import uuid
from datetime import datetime, timezone

import pytest

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.pipelines import ManagedPipelineRun
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines import ontology_operation_runtime
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.runtime.snapshot_access import require_output_snapshot
from backend.modules.permissions.data_access.operation_requirements import set_rule_operations
from backend.modules.permissions.data_access.store import replace_principal_grants
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.api.access.test_data_access_operation_writes import _target
from backend.tests.integration.access.test_pipeline_outbound_access import _pipeline
from backend.tests.support.guest_access import define_dimension, owner_role

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("kind", ["entity", "relationship"])
def test_linked_query_keeps_old_endpoint_and_edge_floor(db_session, project, kind):
    actor = AccessPrincipal("user", str(project.owner_id))
    with tenant_scope(project.tenant_id), principal_scope(actor):
        source = _target(db_session, project)
        source.entity_type = "school"
        endpoint = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="student",
            canonical_name="Linked student",
        )
        db_session.add(source)
        db_session.add(endpoint)
        db_session.flush()
        edge = EntityRelationship(
            project_id=project.id,
            tenant_id=project.tenant_id,
            from_entity_id=source.id,
            to_entity_id=endpoint.id,
            relationship_type="enrolls",
        )
        db_session.add(edge)
        db_session.flush()
        current, node, nodes = _pipeline(db_session, project, source, "notification")
        keys = define_dimension(db_session, project, "selection", ["approved"])
        rule, grant = uuid.uuid4(), uuid.uuid4()
        target_id = endpoint.id if kind == "entity" else edge.id
        floor = AccessRequirements(
            frozenset({ScopeRequirement(keys.dimension, frozenset({keys.keys["approved"]}))})
        )
        with owner_role(db_session):
            set_rule_operations(
                db_session,
                project.id,
                AssetKind(kind),
                target_id,
                rule,
                frozenset({"export"}),
                floor,
                {},
            )
            replace_principal_grants(
                db_session,
                project.id,
                actor,
                source_kind="direct",
                source_id=grant,
                key_ids=[keys.keys["approved"]],
            )
        db_session.commit()
        query = nodes["query"]
        ontology_operation_runtime.dispatch_ontology_operation_node(
            db_session,
            project=project,
            definition_node=ExecutionNode(
                node_key="query",
                node_type="ontology_query",
                config={
                    "entity_type": "school",
                    "include_operations": False,
                    "linked_to": {"target_entity_id": str(endpoint.id)},
                },
                dependencies=[],
                enabled=True,
            ),
            run_node=query,
            run_nodes=nodes,
            actor_id=project.owner_id,
            now=datetime.now(timezone.utc),
        )
        db_session.commit()
        assert len(query.output_assets[0]["rows"]) == 1
        require_output_snapshot(db_session, query, query.output_assets[0], operation="export")
        with owner_role(db_session):
            set_rule_operations(
                db_session,
                project.id,
                AssetKind(kind),
                target_id,
                rule,
                frozenset(),
                AccessRequirements(),
                {},
            )
            replace_principal_grants(
                db_session, project.id, actor, source_kind="direct", source_id=grant, key_ids=[]
            )
        db_session.commit()
        with pytest.raises(ManagedPipelineValidationError, match="cannot export"):
            require_output_snapshot(db_session, query, query.output_assets[0], operation="export")


def test_run_aggregate_values_must_match_verified_node(db_session, project, admin_client):
    from copy import deepcopy

    from backend.modules.managed_pipelines.runs.finalization import stamp_run_node_locator_fields

    admin_client.headers["X-Tenant-Id"] = str(project.tenant_id)
    actor = AccessPrincipal("user", str(project.owner_id))
    with tenant_scope(project.tenant_id), principal_scope(actor):
        source = _target(db_session, project)
        current, node, nodes = _pipeline(db_session, project, source, "notification")
        query = nodes["query"]
        run = db_session.get(ManagedPipelineRun, current.run_id)
        asset = deepcopy(query.output_assets[0])
        asset["rows"][0]["properties"]["status"] = "Forged aggregate"
        run.output_assets = [{**stamp_run_node_locator_fields(asset, query), "output_index": 0}]
        db_session.add(run)
        db_session.commit()
        run_id = run.id
    response = admin_client.get(f"/api/admin/pipelines/runs/{run_id}")
    assert response.status_code == 403
    assert "Forged aggregate" not in response.text


def test_partial_run_reuse_retains_original_receipt_identity(db_session, project):
    from backend.modules.managed_pipelines.runs.reused_outputs import prepare_reused_output_assets
    from backend.modules.managed_pipelines.runtime.snapshot_access import (
        capture_snapshot,
        snapshot_reference,
    )
    from backend.tests.integration.pipelines.test_pipeline_artifact_floors import _declassify, _prepared
    from backend.tests.support.pipeline_writebacks import _persist_notification_run

    actor = AccessPrincipal("user", str(project.owner_id))
    with tenant_scope(project.tenant_id), principal_scope(actor):
        source, current, node, nodes, keys, rule, grant = _prepared(db_session, project, "read")
        old = nodes["query"]
        reused = _persist_notification_run(db_session, project, config={})
        run = db_session.get(ManagedPipelineRun, reused.run_id)
        reused.input_fingerprints = {
            "run_scope": "start_from_node",
            "reused_from_run_id": str(old.run_id),
            "reused_from_run_node_id": str(old.id),
        }
        reused.output_assets = prepare_reused_output_assets(
            db_session, old, run, now=datetime.now(timezone.utc)
        )
        db_session.add(reused)
        db_session.commit()
        asset = reused.output_assets[0]
        require_output_snapshot(db_session, reused, asset, operation="read")
        child = capture_snapshot(
            db_session,
            project,
            reused,
            {"rows": asset["rows"]},
            actor_id=project.owner_id,
            sources=[],
            parents=[snapshot_reference(reused, asset)],
        )
        require_output_snapshot(db_session, reused, child, operation="read")
        _declassify(db_session, project, source, "read", rule, grant)
        for value in (asset, child):
            with pytest.raises(ManagedPipelineValidationError, match="cannot read"):
                require_output_snapshot(db_session, reused, value, operation="read")
