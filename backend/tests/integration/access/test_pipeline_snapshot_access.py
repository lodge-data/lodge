"""Persisted pipeline values retain the access floor from their source snapshot."""

import uuid
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest
from sqlalchemy import text
from sqlmodel import select

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.pipelines import ManagedPipelineWritebackEffect
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines import ontology_operation_runtime
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.runtime import writeback
from backend.modules.permissions.data_access.operation_requirements import set_rule_operations
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.store import replace_principal_grants
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.api.access.test_data_access_operation_writes import _target
from backend.tests.integration.access.test_pipeline_outbound_access import _pipeline
from backend.tests.support.guest_access import define_dimension, owner_role

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("restriction", ["read", "export"])
def test_queued_snapshot_stays_restricted_after_source_declassification(
    db_session, project, monkeypatch, restriction
):
    actor = AccessPrincipal("user", str(project.owner_id))
    with tenant_scope(project.tenant_id), principal_scope(actor):
        source = _target(db_session, project)
        current, node, nodes = _pipeline(db_session, project, source, "notification")
        defined = define_dimension(db_session, project, "snapshot", ["approved"])
        rule, grant = uuid.uuid4(), uuid.uuid4()
        floor = AccessRequirements(
            frozenset({ScopeRequirement(defined.dimension, frozenset({defined.keys["approved"]}))})
        )
        with owner_role(db_session):
            if restriction == "read":
                set_rule_properties(
                    db_session, project.id, AssetKind.ENTITY, source.id, rule, {"status": floor}
                )
            else:
                set_rule_operations(
                    db_session,
                    project.id,
                    AssetKind.ENTITY,
                    source.id,
                    rule,
                    frozenset({"export"}),
                    AccessRequirements(),
                    {"status": floor},
                )
            replace_principal_grants(
                db_session,
                project.id,
                actor,
                source_kind="direct",
                source_id=grant,
                key_ids=[defined.keys["approved"]],
            )
        db_session.commit()
        query = nodes["query"]
        ontology_operation_runtime.dispatch_ontology_operation_node(
            db_session,
            project=project,
            definition_node=ExecutionNode(
                node_key="query",
                node_type="ontology_query",
                config={"include_operations": False},
                dependencies=[],
                enabled=True,
            ),
            run_node=query,
            run_nodes=nodes,
            actor_id=project.owner_id,
            now=datetime.now(timezone.utc),
        )
        db_session.commit()
        assert query.output_assets[0]["rows"][0]["properties"]["status"] == "Original"
        writeback.dispatch_writeback_node(
            db_session,
            project=project,
            definition_node=node,
            run_node=current,
            run_nodes=nodes,
            actor_id=project.owner_id,
            now=datetime.now(timezone.utc),
        )
        db_session.commit()
        effect = db_session.exec(select(ManagedPipelineWritebackEffect)).one()
        with owner_role(db_session):
            if restriction == "read":
                set_rule_properties(db_session, project.id, AssetKind.ENTITY, source.id, rule, {})
            else:
                set_rule_operations(
                    db_session,
                    project.id,
                    AssetKind.ENTITY,
                    source.id,
                    rule,
                    frozenset(),
                    AccessRequirements(),
                    {},
                )
            db_session.execute(
                text(
                    "UPDATE entities SET properties=jsonb_set(properties::jsonb,"
                    "'{status}','\"Public replacement\"') WHERE id=:id"
                ),
                {"id": source.id},
            )
            replace_principal_grants(
                db_session, project.id, actor, source_kind="direct", source_id=grant, key_ids=[]
            )
        db_session.commit()
        send = Mock()
        monkeypatch.setattr(writeback, "send_email", send)
        result = writeback.dispatch_approved_effects(db_session)
        assert result.sent == 0 and result.failed == 1
        assert effect.status == "failed" and "cannot export" in effect.last_error
        send.assert_not_called()


def test_internal_snapshot_reads_do_not_require_export_clearance(db_session, project):
    from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
    from backend.modules.managed_pipelines.runtime.snapshot_access import (
        capture_snapshot,
        require_output_snapshot,
    )
    from backend.modules.managed_pipelines.upstream_rows import upstream_output_rows
    from backend.tests.support.guest_access import restrict_operation

    actor = AccessPrincipal("user", str(project.owner_id))
    with tenant_scope(project.tenant_id), principal_scope(actor):
        source = _target(db_session, project)
        current, node, nodes = _pipeline(db_session, project, source, "notification")
        query = nodes["query"]
        defined = define_dimension(db_session, project, "internal", ["approved"])
        restrict_operation(
            db_session, defined, "entity", source.id, "export", "approved", property_name="status"
        )
        asset = dict(query.output_assets[0])
        asset["rows"] = [{"entity_id": str(source.id), "properties": {"status": "Original"}}]
        query.output_assets = [
            capture_snapshot(
                db_session,
                project,
                query,
                asset,
                actor_id=project.owner_id,
                sources=[
                    {"asset_kind": "entity", "asset_id": str(source.id), "properties": ["status"]}
                ],
                parents=[],
            )
        ]
        db_session.add(query)
        db_session.commit()
        assert (
            upstream_output_rows(
                db_session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                definition_node=node,
                run_nodes=nodes,
            )
            == asset["rows"]
        )
        with pytest.raises(ManagedPipelineValidationError, match="cannot export"):
            require_output_snapshot(db_session, query, query.output_assets[0], operation="export")


@pytest.mark.parametrize("mutation", ["strip", "digest", "node", "receipt", "values"])
def test_saved_output_evidence_cannot_be_removed_or_rebound(db_session, project, mutation):
    from copy import deepcopy

    from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
    from backend.modules.managed_pipelines.runtime.snapshot_access import require_output_snapshot

    actor = AccessPrincipal("user", str(project.owner_id))
    with tenant_scope(project.tenant_id), principal_scope(actor):
        source = _target(db_session, project)
        current, node, nodes = _pipeline(db_session, project, source, "notification")
        query = nodes["query"]
        asset = deepcopy(query.output_assets[0])
        if mutation == "strip":
            asset.pop("snapshot_access")
        elif mutation == "values":
            asset["rows"][0]["properties"]["status"] = "Forged value"
        elif mutation == "digest":
            asset["snapshot_access"]["digest"] = "0" * 64
        elif mutation == "node":
            asset["snapshot_access"]["node_id"] = str(current.id)
        else:
            asset["snapshot_access"]["receipt_id"] = str(uuid.uuid4())
        with pytest.raises(ManagedPipelineValidationError):
            require_output_snapshot(db_session, query, asset, operation="read")


def test_effect_payload_cannot_drop_its_source_evidence(db_session, project, monkeypatch):
    actor = AccessPrincipal("user", str(project.owner_id))
    with tenant_scope(project.tenant_id), principal_scope(actor):
        source = _target(db_session, project)
        current, node, nodes = _pipeline(db_session, project, source, "notification")
        writeback.dispatch_writeback_node(
            db_session,
            project=project,
            definition_node=node,
            run_node=current,
            run_nodes=nodes,
            actor_id=project.owner_id,
            now=datetime.now(timezone.utc),
        )
        db_session.commit()
        effect = db_session.exec(select(ManagedPipelineWritebackEffect)).one()
        effect.payload = {
            key: value for key, value in effect.payload.items() if key != "source_refs"
        }
        db_session.add(effect)
        db_session.commit()
        send = Mock()
        monkeypatch.setattr(writeback, "send_email", send)
        result = writeback.dispatch_approved_effects(db_session)
        assert result.failed == 1 and result.sent == 0
        send.assert_not_called()


def test_unsigned_capture_and_private_evidence_writes_are_refused(db_session, project):
    from sqlalchemy.exc import DBAPIError

    actor = AccessPrincipal("user", str(project.owner_id))
    with tenant_scope(project.tenant_id), principal_scope(actor):
        source = _target(db_session, project)
        _pipeline(db_session, project, source, "notification")
        for statement in (
            "SELECT lodge_capture_pipeline_snapshot('{}','forged','{}')",
            "SELECT * FROM lodge_private.pipeline_snapshot_evidence",
            "DELETE FROM lodge_private.pipeline_snapshot_evidence",
        ):
            with pytest.raises(DBAPIError), db_session.begin_nested():
                db_session.execute(text(statement))


@pytest.mark.parametrize("restriction", ["read", "export"])
def test_run_manifest_and_download_check_retained_snapshot_floor(
    db_session, project, admin_client, restriction
):
    from backend.tests.integration.pipelines.test_pipeline_artifact_floors import _declassify, _prepared

    admin_client.headers["X-Tenant-Id"] = str(project.tenant_id)
    actor = AccessPrincipal("user", str(project.owner_id))
    with tenant_scope(project.tenant_id), principal_scope(actor):
        source, current, node, nodes, keys, rule, grant = _prepared(
            db_session, project, restriction
        )
        run_id = current.run_id
        _declassify(db_session, project, source, restriction, rule, grant)
    manifest = admin_client.get(f"/api/admin/pipelines/runs/{run_id}")
    if restriction == "read":
        assert manifest.status_code == 403
    else:
        assert manifest.status_code == 200
        assert "Private value" in manifest.text
    url = f"/api/admin/pipelines/runs/{run_id}/nodes/query/outputs/0/download?format=json"
    for suffix in ("", "&inline=true"):
        response = admin_client.get(url + suffix)
        if suffix and restriction == "export":
            assert response.status_code == 200
            assert "Private value" in response.text
        else:
            assert response.status_code == 403
            assert "Private value" not in response.text


@pytest.mark.parametrize("tamper", ["signature", "manifest"])
def test_exact_signed_snapshot_capture_cannot_be_forged(db_session, project, monkeypatch, tamper):
    from sqlalchemy.exc import DBAPIError

    from backend.modules.managed_pipelines.runtime import snapshot_access

    actor = AccessPrincipal("user", str(project.owner_id))
    with tenant_scope(project.tenant_id), principal_scope(actor):
        source = _target(db_session, project)
        current, node, nodes = _pipeline(db_session, project, source, "notification")
        original_sign = snapshot_access.sign_auth_assertion
        if tamper == "signature":
            monkeypatch.setattr(
                snapshot_access,
                "sign_auth_assertion",
                lambda audience, payload: (original_sign(audience, payload)[0], "0" * 64),
            )
        else:
            original_scalar = db_session.scalar

            def scalar(statement, params=None, *args, **kwargs):
                if "lodge_capture_pipeline_snapshot" in str(statement):
                    params = {
                        **params,
                        "manifest": params["manifest"].replace('"output"', '"effect"'),
                    }
                return original_scalar(statement, params, *args, **kwargs)

            monkeypatch.setattr(db_session, "scalar", scalar)
        with pytest.raises(DBAPIError) as denied, db_session.begin_nested():
            snapshot_access.capture_snapshot(
                db_session,
                project,
                current,
                {"rows": [{"status": "Original"}]},
                actor_id=project.owner_id,
                sources=[
                    {"asset_kind": "entity", "asset_id": str(source.id), "properties": ["status"]}
                ],
                parents=[],
            )
        assert denied.value.orig.pgcode == "42501"


def test_input_checkpoint_captures_floor_before_actual_node_work(db_session, project, monkeypatch):
    from sqlalchemy.exc import DBAPIError

    from backend.modules.managed_pipelines.runs import node_dispatch
    from backend.tests.integration.pipelines.test_pipeline_artifact_floors import _declassify, _prepared

    actor = AccessPrincipal("user", str(project.owner_id))
    with tenant_scope(project.tenant_id), principal_scope(actor):
        source, current, node, nodes, keys, rule, grant = _prepared(db_session, project, "read")
        # Use a second fresh node, whose input floor can only be captured by the
        # real central dispatcher before the producer changes the source.
        from backend.tests.support.pipeline_writebacks import _persist_notification_run

        fresh = _persist_notification_run(db_session, project, config={})
        selected = ExecutionNode(
            node_key=fresh.node_key,
            node_type="ontology_query",
            config={"static_input_assets": [{"asset_kind": "entity", "asset_id": str(source.id)}]},
            dependencies=[],
            enabled=True,
        )

        def produce(session, **kwargs):
            _declassify(session, project, source, "read", rule, grant)
            fresh.status = "succeeded"
            fresh.output_assets = [
                {"asset_kind": "primitive_asset_bundle", "rows": [{"value": "Protected result"}]}
            ]
            session.add(fresh)

        monkeypatch.setattr(node_dispatch, "_dispatch_ready_node_by_type", produce)
        with pytest.raises(DBAPIError) as denied:
            node_dispatch._dispatch_ready_node(
                db_session,
                project=project,
                definition_node=selected,
                run_node=fresh,
                run_nodes={fresh.node_key: fresh},
                ordered_nodes=[selected],
                actor_id=project.owner_id,
                now=datetime.now(timezone.utc),
            )
        assert denied.value.orig.pgcode == "42501"
        db_session.rollback()
