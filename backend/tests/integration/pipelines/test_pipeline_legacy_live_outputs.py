"""Outputs saved before access receipts are read through their live asset's current access."""

import pytest
from sqlalchemy import text

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.runtime.snapshot_access import (
    live_reference,
    require_output_snapshot,
)
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.api.access.test_data_access_operation_writes import _target
from backend.tests.integration.access.test_pipeline_outbound_access import _pipeline
from backend.tests.support.guest_access import define_dimension, owner_role

pytestmark = pytest.mark.integration


def _legacy_reference_run(session, project):
    """A run whose step output predates receipts and only names a live entity."""
    source = _target(session, project)
    _current, _node, nodes = _pipeline(session, project, source, "notification")
    query = nodes["query"]
    source_id = source.id
    query.output_assets = [
        {"asset_kind": "entity", "asset_id": str(source_id), "role": "legacy_output"}
    ]
    session.add(query)
    session.commit()
    # Return the id, not the row: once hidden, the row no longer loads for this viewer.
    return source_id, query


def _hide(session, project, entity_id):
    defined = define_dimension(session, project, "legacy", ["approved"])
    with owner_role(session):
        requirement = intern_requirements(
            session,
            project.id,
            AccessRequirements(
                frozenset(
                    {ScopeRequirement(defined.dimension, frozenset({defined.keys["approved"]}))}
                )
            ),
        )
        session.execute(
            text("UPDATE entities SET own_access_tuple_id=:tuple WHERE id=:id"),
            {"tuple": requirement, "id": entity_id},
        )
    session.commit()


def test_only_pure_references_without_receipts_are_live():
    reference = {"asset_kind": "datatable", "asset_id": "cccccccc-0000-4000-8000-000000000012"}
    connector_output = {
        **reference,
        "role": "connector_output",
        "metadata": {"mode": "upsert", "rows": 313, "display_name": "espn_plays"},
    }

    assert live_reference(connector_output) is not None
    assert live_reference({**reference, "display_name": "Plays", "row_count": 145}) is not None
    # Fields that could quote source values keep the receipt requirement.
    assert live_reference({**reference, "ai_provenance": {"prompt": "secret"}}) is None
    assert live_reference({**connector_output, "metadata": {"warnings": ["row 3: x"]}}) is None
    assert live_reference({**reference, "metadata": {"display_name": {"nested": 1}}}) is None
    assert live_reference({**reference, "summary": "quoted"}) is None
    assert live_reference({**reference, "preview_rows": [{"a": 1}]}) is None
    assert live_reference({**reference, "rows": []}) is None
    assert live_reference({**reference, "snapshot_access": {}}) is None
    assert live_reference({"asset_kind": "primitive_asset_bundle", "rows": []}) is None
    assert live_reference({"asset_kind": "datatable", "asset_id": "not-a-uuid"}) is None
    assert live_reference({"asset_kind": "not_a_kind", "asset_id": reference["asset_id"]}) is None


def test_legacy_reference_follows_the_live_assets_current_access(db_session, project):
    actor = AccessPrincipal("user", str(project.owner_id))
    with tenant_scope(project.tenant_id), principal_scope(actor):
        source_id, query = _legacy_reference_run(db_session, project)
        output = query.output_assets[0]

        verified = require_output_snapshot(db_session, query, output, operation="read")
        assert verified["live_reference"]["asset_id"] == str(source_id)

        _hide(db_session, project, source_id)
        for as_run_actor in (False, True):
            with pytest.raises(ManagedPipelineValidationError, match="cannot read"):
                require_output_snapshot(
                    db_session, query, output, operation="read", as_run_actor=as_run_actor
                )


def test_legacy_output_that_quotes_values_still_needs_a_receipt(db_session, project):
    actor = AccessPrincipal("user", str(project.owner_id))
    with tenant_scope(project.tenant_id), principal_scope(actor):
        source_id, query = _legacy_reference_run(db_session, project)
        quoted = {**query.output_assets[0], "preview_rows": [{"status": "Private value"}]}

        with pytest.raises(ManagedPipelineValidationError, match="no access evidence"):
            require_output_snapshot(db_session, query, quoted, operation="read")


def test_run_read_shows_legacy_references_only_to_people_who_can_read_them(
    db_session, project, admin_client
):
    admin_client.headers["X-Tenant-Id"] = str(project.tenant_id)
    actor = AccessPrincipal("user", str(project.owner_id))
    with tenant_scope(project.tenant_id), principal_scope(actor):
        source_id, query = _legacy_reference_run(db_session, project)
    url = f"/api/admin/pipelines/runs/{query.run_id}?include_unavailable=true"

    visible = admin_client.get(url)
    assert visible.status_code == 200
    assert not visible.json().get("content_withheld")
    outputs = [
        a for n in visible.json()["nodes"] if n["node_key"] == "query" for a in n["output_assets"]
    ]
    assert outputs and outputs[0]["asset_id"] == str(source_id)

    with tenant_scope(project.tenant_id), principal_scope(actor):
        _hide(db_session, project, source_id)
    hidden = admin_client.get(url)
    assert hidden.status_code == 200
    assert hidden.json()["content_withheld"] is True
    assert str(source_id) not in hidden.text
