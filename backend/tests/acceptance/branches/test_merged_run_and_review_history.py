"""Run history, evidence and review a branch recorded are Main's after the merge.

On top of the season branch (``scenario.py``), the branch records the history
and configuration Main's readers use for the things it merges:

- an automation it created, with a run, a node's outputs, a run event and a
  backfill (the automation's run history and graph outputs);
- a connector and a transform it created, with a connector sync job and a
  transform run (sync history, "last run" and usage);
- a verification run on the Badgers (an operation), with a human disposition,
  the object state transition it made, a world snapshot and coverage evidence
  on Main's site model;
- a rejected, protected graph fact between two Main teams (Main had it open),
  and an extraction item parked for review from the Scouting table;
- a projection policy for the Scouting table and a project-wide default that
  replaces Main's.

Main reads the same through the endpoints and reader functions the app uses.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.core.connectors.security.crypto import encrypt_credentials
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.file_asset import FileAsset
from backend.models.knowledge.engineering_verification_dispositions import (
    EngineeringVerificationDisposition,
)
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_graph_fact_proposals import OntologyGraphFactProposal
from backend.models.knowledge.ontology_operations import (
    OntologyObjectStateTransition,
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.knowledge.ontology_projection_policies import OntologyProjectionPolicy
from backend.models.knowledge.ontology_resolution_observations import OntologyRawObservation
from backend.models.knowledge.site_models import SiteModelVersion, SpatialWorldSnapshot
from backend.models.knowledge.spatial_coverage import SpatialCoverageEvidence
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.pipelines.runs import (
    ManagedPipelineBackfill,
    ManagedPipelineRun,
    ManagedPipelineRunEvent,
    ManagedPipelineRunNode,
)
from backend.models.transforms.storage import Transform
from backend.models.transforms.usage_events import TransformUsageEvent
from backend.tests.acceptance.branches import scenario as fixture_scenario
from backend.tests.acceptance.branches.repaired_merge import MERGE_PATHS, merge_via
from backend.tests.integration.branches.branch_merge_helpers import commit_everything

NOW = datetime(2026, 2, 1, tzinfo=timezone.utc)


def _base(scenario: fixture_scenario.Scenario) -> dict[str, Any]:
    return {"tenant_id": scenario.project.tenant_id, "project_id": scenario.project.id}


def _main_site_model(session: Session, scenario: fixture_scenario.Scenario) -> SiteModelVersion:
    base = _base(scenario)
    facility = Entity(**base, entity_type="facility", canonical_name="Home arena")
    evidence = FileAsset(
        **base,
        name="Arena scan",
        filename="arena.glb",
        content_type="model/gltf-binary",
        size_bytes=1,
        blob_key=f"tests/{uuid.uuid4()}/arena.glb",
        content_hash="c" * 64,
    )
    session.add_all([facility, evidence])
    session.flush()
    model = SiteModelVersion(
        **base,
        facility_entity_id=facility.id,
        source_file_id=evidence.id,
        name="Arena",
        version=1,
        source_format="glb",
        status="ready",
        manifest={"root": "arena.glb", "paths": ["arena.glb"]},
        activated_at=NOW,
    )
    session.add(model)
    session.commit()
    return model


def _main_state(session: Session, scenario: fixture_scenario.Scenario) -> dict[str, Any]:
    """Main's own rows the branch's meet: an open fact and a default policy."""

    base = _base(scenario)
    badgers, wolverines = scenario.teams["Badgers"], scenario.teams["Wolverines"]
    session.add_all(
        [
            OntologyGraphFactProposal(
                **base,
                proposal_key="rival_of:badgers:wolverines",
                fact_kind="relationship",
                title="Badgers rival Wolverines",
                from_entity_id=badgers,
                to_entity_id=wolverines,
                relationship_type="rival_of",
            ),
            OntologyProjectionPolicy(**base, target_asset_key="ontology", mode="immediate"),
        ]
    )
    operation_type = OntologyOperationTypeDefinition(
        **base,
        name="verify_arena",
        display_name="Verify arena",
        target_entity_type="team",
        execution_adapter="resource_task",
    )
    session.add(operation_type)
    session.commit()
    return {
        "operation_type": operation_type.id,
        "site_model": _main_site_model(session, scenario).id,
    }


def _branch_work(
    session: Session, scenario: fixture_scenario.Scenario, main: dict[str, Any]
) -> dict[str, Any]:
    base = _base(scenario)
    badgers, wolverines = scenario.teams["Badgers"], scenario.teams["Wolverines"]
    with project_branch_scope(scenario.branch.id):
        automation = ManagedPipelineDefinition(
            **base,
            name="Nightly scouting",
            owner_id=scenario.project.owner_id,
            created_by=scenario.project.owner_id,
            updated_by=scenario.project.owner_id,
        )
        connector = ConnectorConfig(
            **base,
            connector_type="coingecko",
            display_name="Scores feed",
            credentials_encrypted=encrypt_credentials({}),
            status="active",
            config_json={},
        )
        transform = Transform(
            **base,
            display_name="Scouting rollup",
            kind="sql",
            source_code="SELECT 1 AS value",
            inputs=[],
        )
        operation = OntologyOperationRun(
            **base,
            operation_type_id=main["operation_type"],
            target_entity_id=badgers,
            status="succeeded",
        )
        session.add_all([automation, connector, transform, operation])
        session.flush()
        run = ManagedPipelineRun(
            **base,
            definition_id=automation.id,
            run_key=f"manual:{uuid.uuid4()}",
            definition_version=1,
            actor_id=scenario.project.owner_id,
            trigger_reason="manual",
            status="succeeded",
            started_at=NOW,
            completed_at=NOW,
            output_assets=[
                {"asset_kind": "datatable", "asset_id": str(scenario.scouting_table_id)}
            ],
        )
        session.add(run)
        session.flush()
        run_node = ManagedPipelineRunNode(
            **base,
            run_id=run.id,
            definition_id=automation.id,
            node_key="scout",
            node_type="transform_run",
            status="succeeded",
            output_assets=[
                {"asset_kind": "datatable", "asset_id": str(scenario.scouting_table_id)}
            ],
        )
        session.add(run_node)
        session.flush()
        from backend.modules.managed_pipelines.runs.finalization import (
            stamp_run_node_locator_fields,
        )
        from backend.modules.managed_pipelines.runtime.snapshot_access import capture_snapshot

        run_node.output_assets = [
            capture_snapshot(
                session,
                scenario.project,
                run_node,
                run_node.output_assets[0],
                actor_id=scenario.project.owner_id,
                sources=[
                    {
                        "asset_kind": "datatable",
                        "asset_id": str(scenario.scouting_table_id),
                        "properties": [],
                    }
                ],
                parents=[],
            )
        ]
        run.output_assets = [
            {
                **stamp_run_node_locator_fields(run_node.output_assets[0], run_node),
                "output_index": 0,
            }
        ]
        session.add_all(
            [
                run_node,
                ManagedPipelineRunEvent(
                    **base, run_id=run.id, node_key="scout", kind="node.completed", emitted_at=NOW
                ),
                ManagedPipelineBackfill(
                    **base, definition_id=automation.id, run_id=run.id, window_end=NOW
                ),
                IngestionJob(
                    **base,
                    connector_id=connector.id,
                    job_type="connector_sync",
                    status="completed",
                    started_by=scenario.project.owner_id,
                    started_at=NOW,
                    completed_at=NOW,
                ),
                TransformUsageEvent(
                    **base,
                    transform_id=transform.id,
                    kind="sql",
                    outcome="success",
                    duration_ms=5,
                    emitted_at=NOW,
                ),
                EngineeringVerificationDisposition(
                    **base,
                    operation_run_id=operation.id,
                    criterion_id="arena-capacity",
                    request_id=uuid.uuid4(),
                    assessment_sha256="a" * 64,
                    decision="accept",
                    rationale="Reviewed on site",
                    authority={"role": "engineer"},
                    decided_at=NOW,
                ),
                OntologyObjectStateTransition(
                    **base,
                    entity_id=badgers,
                    entity_type="team",
                    from_state=None,
                    to_state="verified",
                    entered_at=NOW,
                    actor_kind="system",
                    operation_run_id=operation.id,
                ),
                SpatialWorldSnapshot(
                    **base,
                    site_model_id=main["site_model"],
                    captured_at=NOW,
                    source_operation_run_id=operation.id,
                    content_hash="d" * 64,
                    entity_count=1,
                    snapshot={"entities": []},
                ),
                SpatialCoverageEvidence(
                    **base,
                    site_model_id=main["site_model"],
                    source_operation_run_id=operation.id,
                    frame_entity_id=badgers,
                    observer_entity_id=wolverines,
                    origin_x_m=0,
                    origin_y_m=0,
                    origin_z_m=0,
                    endpoint_x_m=1,
                    endpoint_y_m=1,
                    endpoint_z_m=1,
                    terminal_kind="clear",
                    observed_at=NOW,
                    source_locator={"run": str(operation.id)},
                    claim_fingerprint="f" * 64,
                    payload_hash="e" * 64,
                ),
                OntologyGraphFactProposal(
                    **base,
                    proposal_key="rival_of:badgers:wolverines",
                    fact_kind="relationship",
                    status="rejected",
                    protected=True,
                    title="Badgers rival Wolverines",
                    from_entity_id=badgers,
                    to_entity_id=wolverines,
                    relationship_type="rival_of",
                    decided_at=NOW,
                ),
                OntologyRawObservation(
                    **base,
                    observation_kind="property",
                    raw_name="Wingspan",
                    normalized_name="wingspan",
                    source_asset_kind="datatable",
                    source_asset_id=scenario.scouting_table_id,
                ),
                OntologyProjectionPolicy(
                    **base,
                    source_asset_kind="datatable",
                    source_asset_id=scenario.scouting_table_id,
                    target_asset_key="ontology",
                    mode="manual",
                ),
                OntologyProjectionPolicy(**base, target_asset_key="ontology", mode="manual"),
            ]
        )
        session.commit()
        ids = {
            "automation": automation.id,
            "connector": connector.id,
            "transform": transform.id,
            "operation": operation.id,
        }
    commit_everything(session, scenario.branch)
    return ids


def _read(
    client: TestClient,
    session: Session,
    scenario: fixture_scenario.Scenario,
    ids: dict[str, Any],
    *,
    branch: bool,
) -> dict[str, Any]:
    headers = scenario.headers if branch else {}
    project = str(scenario.project.id)

    def get(path: str, **params: Any) -> Any:
        response = client.get(path, params=params, headers=headers)
        assert response.status_code == 200, f"{path}: {response.text}"
        return response.json()

    view: dict[str, Any] = {
        "automation_runs": sorted(
            (row["status"], row["run_key"].split(":")[0])
            for row in get(
                "/api/admin/pipelines/runs",
                project_id=project,
                definition_id=str(ids["automation"]),
            )
        ),
        "lifecycle": [
            (row["to_state"], row["operation_run_id"])
            for row in get(
                f"/api/ontology/entities/{scenario.teams['Badgers']}/lifecycle", project_id=project
            )["history"]["transitions"]
        ],
        "facts": sorted(
            (row["proposal_key"], row["status"], row["protected"])
            for row in get("/api/admin/ontology/fact-proposals", project_id=project)["items"]
        ),
        "policies": {
            name: get(
                "/api/admin/ontology/projection-policies/effective",
                project_id=project,
                source_asset_kind="datatable",
                source_asset_id=str(asset_id),
                target_asset_key="ontology",
            )["mode"]
            for name, asset_id in (
                ("box", scenario.box_table_id),
                ("scouting", scenario.scouting_table_id),
            )
        },
    }
    tables = (
        (ManagedPipelineRunNode, ManagedPipelineRunNode.definition_id, ids["automation"]),
        (ManagedPipelineRunEvent, None, None),
        (ManagedPipelineBackfill, ManagedPipelineBackfill.definition_id, ids["automation"]),
        (IngestionJob, IngestionJob.connector_id, ids["connector"]),
        (TransformUsageEvent, TransformUsageEvent.transform_id, ids["transform"]),
        (
            EngineeringVerificationDisposition,
            EngineeringVerificationDisposition.operation_run_id,
            ids["operation"],
        ),
        (SpatialWorldSnapshot, SpatialWorldSnapshot.source_operation_run_id, ids["operation"]),
        (
            SpatialCoverageEvidence,
            SpatialCoverageEvidence.source_operation_run_id,
            ids["operation"],
        ),
        (
            OntologyRawObservation,
            OntologyRawObservation.source_asset_id,
            scenario.scouting_table_id,
        ),
    )
    session.expire_all()
    with project_branch_scope(scenario.branch.id if branch else None):
        for model, column, value in tables:
            statement = select(model).where(col(model.project_id) == scenario.project.id)
            if column is not None:
                statement = statement.where(col(column) == value)
            view[model.__tablename__] = len(session.exec(statement).all())
    return view


@pytest.mark.parametrize("merge_path", MERGE_PATHS)
def test_run_evidence_and_review_history_is_mains_after_the_merge(
    admin_client: TestClient,
    db_session: Session,
    branch_built: fixture_scenario.Scenario,
    monkeypatch: pytest.MonkeyPatch,
    merge_path: str,
    subtests: Any,
) -> None:
    scenario = branch_built
    main_state = _main_state(db_session, scenario)
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.models.access.users import User

    actor = db_session.get(User, scenario.project.owner_id)
    with (
        tenant_scope(scenario.project.tenant_id),
        principal_scope(
            AccessPrincipal(
                "user",
                str(actor.id),
                system_admin=actor.is_admin and actor.tenant_id is None,
            )
        ),
    ):
        ids = _branch_work(db_session, scenario, main_state)
    branch_view = _read(admin_client, db_session, scenario, ids, branch=True)
    with subtests.test(msg="the branch view holds the history"):
        assert branch_view["automation_runs"] == [("succeeded", "manual")]
        assert branch_view["lifecycle"] == [("verified", str(ids["operation"]))]
        assert ("rival_of:badgers:wolverines", "rejected", True) in branch_view["facts"]
        assert branch_view["policies"] == {"box": "manual", "scouting": "manual"}
        counts = {key: value for key, value in branch_view.items() if isinstance(value, int)}
        assert counts and set(counts.values()) == {1}, counts

    merge_via(merge_path, admin_client, db_session, scenario, monkeypatch)
    main_view = _read(admin_client, db_session, scenario, ids, branch=False)
    with subtests.test(msg="Main reads what the branch read"):
        assert main_view == branch_view
