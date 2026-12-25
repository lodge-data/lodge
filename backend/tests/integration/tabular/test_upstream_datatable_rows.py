"""Upstream datatable hydration for row-consuming pipeline nodes.

In a LIVE run every function output is a materialized DataTable
reference (the manifest validator strips inline rows), so consumers like
operation_propose must hydrate rows through the tiered table reader or a
workflow that passed sandbox verification silently produces zero rows on
its first live run.
"""

from __future__ import annotations

import uuid

import pandas as pd
import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.ontology_operation_helpers import _target_rows
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError
from backend.modules.managed_pipelines.upstream_rows import (
    upstream_output_roles,
    upstream_output_rows,
)
from backend.tests.support.owner_privileges import schema_owner
from backend.tests.support.pipeline_actors import pipeline_actor_scope as pipeline_actor_scope
from backend.tests.support.pipeline_writebacks import (
    _persist_notification_run,
    seal_pipeline_fixture_output,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("pipeline_actor_scope")]


def _upstream_node(
    db_session: Session, project: Project, output_assets: list[dict]
) -> ManagedPipelineRunNode:
    """A saved run step whose outputs carry the access receipts a real step writes."""
    node = _persist_notification_run(db_session, project, config={})
    node.node_key = "normalize_campaign_rows"
    node.node_type = "function_run"
    node.output_assets = output_assets
    seal_pipeline_fixture_output(db_session, project, node)
    db_session.commit()
    return node


def _propose_node(role: str) -> ExecutionNode:
    return ExecutionNode(
        node_key="create_campaign_drafts",
        node_type="operation_propose",
        config={
            "upstream_node_key": "normalize_campaign_rows",
            "upstream_output_role": role,
        },
        dependencies=[{"node_key": "normalize_campaign_rows"}],
        enabled=True,
    )


def test_propose_hydrates_materialized_datatable_output(
    db_session: Session,
    project: Project,
) -> None:
    """The live-run shape: role + datatable asset_id, no inline rows."""

    datatable = create_table_from_dataframe(
        db_session,
        project.id,
        "Eligible Campaign Draft Rows",
        pd.DataFrame(
            [
                {"campaign_name": "St Mary outreach", "campaign_properties": "{}"},
                {"campaign_name": "St Paul outreach", "campaign_properties": "{}"},
            ]
        ),
    )
    db_session.commit()
    upstream = _upstream_node(
        db_session,
        project,
        [
            {
                "role": "campaign_rows",
                "asset_kind": "datatable",
                "asset_id": str(datatable.id),
                "row_count": 2,
            }
        ],
    )

    rows = _target_rows(
        db_session,
        project,
        _propose_node("campaign_rows"),
        {"normalize_campaign_rows": upstream},
    )

    assert sorted(row["campaign_name"] for row in rows) == [
        "St Mary outreach",
        "St Paul outreach",
    ]


def test_datatable_hydration_rejects_cross_project_reference(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    other_project = Project(
        name="Other project",
        description="cross-project datatable must not hydrate",
        owner_id=admin_user.id,
        tenant_id=project.tenant_id,
    )
    db_session.add(other_project)
    db_session.flush()
    foreign_table = create_table_from_dataframe(
        db_session,
        other_project.id,
        "Foreign rows",
        pd.DataFrame([{"campaign_name": "not yours"}]),
    )
    db_session.commit()
    upstream = _upstream_node(
        db_session,
        project,
        [
            {
                "role": "campaign_rows",
                "asset_kind": "datatable",
                "asset_id": str(foreign_table.id),
            }
        ],
    )

    with pytest.raises(ManagedPipelineValidationError, match="outside the project"):
        _target_rows(
            db_session,
            project,
            _propose_node("campaign_rows"),
            {"normalize_campaign_rows": upstream},
        )


def test_missing_datatable_fails_loud_not_silent(
    db_session: Session,
    project: Project,
) -> None:
    upstream = _upstream_node(
        db_session,
        project,
        [
            {
                "role": "campaign_rows",
                "asset_kind": "datatable",
                "asset_id": str(uuid.uuid4()),
            }
        ],
    )

    with pytest.raises(ManagedPipelineValidationError, match="outside the project"):
        _target_rows(
            db_session,
            project,
            _propose_node("campaign_rows"),
            {"normalize_campaign_rows": upstream},
        )


def test_role_filter_skips_unconsumed_datatables(
    db_session: Session,
    project: Project,
) -> None:
    """A datatable output whose role is not consumed is never hydrated -
    a missing/foreign table in an unrelated output cannot fail the node."""

    upstream = _upstream_node(
        db_session,
        project,
        [
            {
                "role": "unrelated_rows",
                "asset_kind": "datatable",
                "asset_id": str(uuid.uuid4()),
            },
            {
                "role": "campaign_rows",
                "rows": [{"campaign_name": "inline wins"}],
            },
        ],
    )

    rows = _target_rows(
        db_session,
        project,
        _propose_node("campaign_rows"),
        {"normalize_campaign_rows": upstream},
    )

    assert rows == [{"campaign_name": "inline wins"}]


def test_enrichment_reader_hydrates_datatables_without_role_filter(
    db_session: Session,
    project: Project,
) -> None:
    datatable = create_table_from_dataframe(
        db_session,
        project.id,
        "Addresses",
        pd.DataFrame([{"address": "1 Main St"}]),
    )
    db_session.commit()
    upstream = _upstream_node(
        db_session,
        project,
        [
            {
                "role": "function_output",
                "asset_kind": "datatable",
                "asset_id": str(datatable.id),
            }
        ],
    )
    consumer = ExecutionNode(
        node_key="geocode_rows",
        node_type="geocode",
        config={"upstream_node_key": "normalize_campaign_rows"},
        dependencies=[{"node_key": "normalize_campaign_rows"}],
        enabled=True,
    )

    rows = upstream_output_rows(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        definition_node=consumer,
        run_nodes={"normalize_campaign_rows": upstream},
        roles=None,
    )

    assert rows == [{"address": "1 Main St"}]


def test_datatable_hydration_rejects_cross_tenant_reference(
    db_session: Session,
    project: Project,
) -> None:
    """Same tenant guard the sibling hydrators enforce - a mis-stamped
    project_id must not be enough to leak another tenant's rows."""

    datatable = create_table_from_dataframe(
        db_session,
        project.id,
        "Mis-stamped rows",
        pd.DataFrame([{"campaign_name": "foreign tenant"}]),
    )
    datatable_id = datatable.id
    other_tenant_id = uuid.uuid4()
    # Row security hides a table of another organization, so it reads as missing.
    # The database refuses to move a stored table between organizations, so the
    # wrong stamp is written without its triggers.
    with schema_owner(db_session):
        db_session.execute(text("SET LOCAL session_replication_role = replica"))
        db_session.execute(
            text("UPDATE data_tables SET tenant_id = :tenant WHERE id = :id"),
            {"tenant": other_tenant_id, "id": datatable_id},
        )
        db_session.execute(text("SET LOCAL session_replication_role = origin"))
    db_session.commit()
    upstream = _upstream_node(
        db_session,
        project,
        [
            {
                "role": "campaign_rows",
                "asset_kind": "datatable",
                "asset_id": str(datatable_id),
            }
        ],
    )

    with pytest.raises(ManagedPipelineValidationError, match="outside the project"):
        _target_rows(
            db_session,
            project,
            _propose_node("campaign_rows"),
            {"normalize_campaign_rows": upstream},
        )


def test_upstream_binding_resolves_from_materialized_datatable(
    db_session: Session,
    project: Project,
) -> None:
    """$upstream config bindings hydrate materialized datatable outputs
    too - a binding that verified in the sandbox (inline rows) must keep
    resolving on the first live run."""

    from backend.modules.managed_pipelines.trigger_bindings import (
        resolve_upstream_bindings,
    )

    datatable = create_table_from_dataframe(
        db_session,
        project.id,
        "Selected campaign",
        pd.DataFrame([{"campaign_entity_id": "e-123"}]),
    )
    db_session.commit()
    upstream = _upstream_node(
        db_session,
        project,
        [
            {
                "role": "campaign_rows",
                "asset_kind": "datatable",
                "asset_id": str(datatable.id),
            }
        ],
    )
    consumer = ExecutionNode(
        node_key="notify",
        node_type="notification",
        config={
            "target": {
                "$upstream": {
                    "node_key": "normalize_campaign_rows",
                    "field": "campaign_entity_id",
                }
            }
        },
        dependencies=[{"node_key": "normalize_campaign_rows"}],
        enabled=True,
    )

    resolved = resolve_upstream_bindings(
        consumer,
        {"normalize_campaign_rows": upstream},
        session=db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )

    assert resolved.config["target"] == "e-123"


def test_upstream_output_roles_lists_offered_roles() -> None:
    upstream = ManagedPipelineRunNode(
        id=uuid.uuid4(),
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        node_key="normalize_campaign_rows",
        node_type="function_run",
        output_assets=[
            {"role": "campaign_rows", "asset_kind": "datatable", "asset_id": str(uuid.uuid4())},
            {"role": "campaign_recipient_rows", "rows": []},
        ],
    )

    assert upstream_output_roles(
        _propose_node("campaign_rows"),
        {"normalize_campaign_rows": upstream},
    ) == ["campaign_rows", "campaign_recipient_rows"]
