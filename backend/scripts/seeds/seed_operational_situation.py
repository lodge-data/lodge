"""Seed a complete, restorable operational situation into a network workspace."""

from __future__ import annotations

import argparse
import uuid
from datetime import datetime, timezone

from sqlmodel import Session, col, select

import backend.modules.ontology  # noqa: F401
from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.access.users import User
from backend.models.assets.provenance_operations import ORIGIN_DETERMINISTIC_SYSTEM
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.models.registry import register_models
from backend.models.workspaces.network import NetworkWorkspace
from backend.models.workspaces.snapshots import WorkspaceSnapshot
from backend.modules.assets import AssetKind
from backend.modules.ontology.operations import (
    approve_operation_run,
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.ontology.operations.resource_task import execute_resource_task
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.modules.provenance.mutation_gateway import record_asset_state_write
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine
from backend.scripts.seeds.seed_geo_alert_demo import ensure_vehicle

TARGET_NAME = "Seed Truck (placed)"


def _course(
    *,
    objective: str,
    duration: int,
    resource: Entity,
    route_kind: str,
    route: list[list[float]],
    risk: str,
    confidence: float,
) -> dict[str, object]:
    return {
        "objective": objective,
        "duration_minutes": duration,
        "dependencies": ["Dispatch supervisor approval"],
        "resources": [{"id": str(resource.id), "name": resource.canonical_name, "available": True}],
        "feasibility": "feasible",
        "expected_risk": risk,
        "confidence": confidence,
        "assumptions": ["Road access remains open", "Resource remains available"],
        "route_kind": route_kind,
        "route": route,
    }


def _seed_courses_of_action(session: Session, project: Project) -> tuple[int, int]:
    target = session.exec(
        select(Entity)
        .where(col(Entity.project_id) == project.id)
        .where(col(Entity.canonical_name) == TARGET_NAME)
    ).first()
    if target is None:
        return 0, 0
    owner = session.get(User, project.owner_id)
    if owner is None:
        raise SystemExit("Project owner is unavailable")
    resources = []
    for name, coordinates in (
        ("Golden Response Team Alpha", (-105.2090, 39.7562)),
        ("Golden Survey Unit Bravo", (-105.2360, 39.7480)),
    ):
        resource = ensure_vehicle(
            session,
            project=project,
            entity_type=target.entity_type,
            name=name,
            coordinates=coordinates,
            actor_id=owner.id,
        )
        resources.append(resource)
    definitions = [
        (
            "dispatch_response_team",
            "Dispatch response team",
            resources[0],
            _course(
                objective="Inspect the stopped vehicle and restore service",
                duration=35,
                resource=resources[0],
                route_kind="planned",
                route=[[-105.2090, 39.7562], [-105.2147, 39.7559], [-105.2211, 39.7555]],
                risk="low",
                confidence=0.91,
            ),
        ),
        (
            "dispatch_survey_unit",
            "Dispatch survey unit",
            resources[1],
            _course(
                objective="Verify access and document the affected approach",
                duration=50,
                resource=resources[1],
                route_kind="alternative",
                route=[[-105.2360, 39.7480], [-105.2280, 39.7519], [-105.2211, 39.7555]],
                risk="medium",
                confidence=0.78,
            ),
        ),
    ]
    operation_rows: list[OntologyOperationTypeDefinition] = []
    for name, display_name, resource, course in definitions:
        operation = session.exec(
            select(OntologyOperationTypeDefinition)
            .where(col(OntologyOperationTypeDefinition.project_id) == project.id)
            .where(col(OntologyOperationTypeDefinition.name) == name)
        ).first()
        if operation is None:
            operation = create_operation_type(
                session,
                project=project,
                name=name,
                display_name=display_name,
                target_entity_type=target.entity_type,
                description=str(course["objective"]),
                approval_policy={"requires_approval": True, "required_role": "editor"},
                execution_adapter="resource_task",
                adapter_config={
                    "roles": [
                        {
                            "name": "responder",
                            "entity_refs": [f"entity:{resource.id}"],
                        }
                    ],
                    "course_of_action": course,
                },
                actor_id=owner.id,
            )
        operation_rows.append(operation)
    existing = list(
        session.exec(
            select(OntologyOperationRun)
            .where(col(OntologyOperationRun.target_entity_id) == target.id)
            .where(
                col(OntologyOperationRun.operation_type_id).in_([row.id for row in operation_rows])
            )
        )
    )
    if not any(run.operation_type_id == operation_rows[0].id for run in existing):
        create_operation_run(
            session,
            operation_type=operation_rows[0],
            target_entity=target,
            actor_id=owner.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
            rationale="Fastest feasible response with confirmed availability",
        )
    if not any(run.operation_type_id == operation_rows[1].id for run in existing):
        run = create_operation_run(
            session,
            operation_type=operation_rows[1],
            target_entity=target,
            actor_id=owner.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
            rationale="Seeded auditable alternative outcome",
        )
        approve_operation_run(
            session,
            run=run,
            actor_id=owner.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
        execute_operation_run(
            session,
            run=run,
            actor_id=owner.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
        execute_resource_task(session, run_id=run.id)
    return len(operation_rows), len(resources)


def _demo_state(workspace_id: uuid.UUID) -> dict[str, object]:
    now = datetime.now(timezone.utc).isoformat()
    annotations = [
        {
            "id": "seed-annotation-point",
            "kind": "point",
            "label": "Dispatch decision",
            "geometry": {"type": "Point", "coordinates": [-87.6244, 41.8788]},
            "created_at": now,
        },
        {
            "id": "seed-annotation-line",
            "kind": "line",
            "label": "Observed northbound movement",
            "geometry": {
                "type": "LineString",
                "coordinates": [
                    [-87.6325, 41.8660],
                    [-87.6280, 41.8760],
                    [-87.6240, 41.8870],
                ],
            },
            "created_at": now,
        },
        {
            "id": "seed-annotation-area",
            "kind": "polygon",
            "label": "Service disruption area",
            "geometry": {
                "type": "Polygon",
                "coordinates": [
                    [
                        [-87.642, 41.869],
                        [-87.608, 41.869],
                        [-87.608, 41.892],
                        [-87.642, 41.892],
                        [-87.642, 41.869],
                    ]
                ],
            },
            "created_at": now,
        },
    ]
    return {
        "workspace_id": str(workspace_id),
        "graphs": [{"kind": "ontology", "view": "geographic"}],
        "situation": {
            "title": "Chicago service disruption",
            "question": "Which active vehicles should be rerouted before the next incident?",
            "summary": "Live vehicles are crossing an elevated-risk service area near the Loop.",
            "next_action": "Review the affected tracks, then assign a reroute operation.",
            "status": "active",
            "severity": "elevated",
        },
        "pane_states": [
            {
                "geo_camera": {
                    "longitude": -87.6298,
                    "latitude": 41.8814,
                    "zoom": 12.2,
                    "pitch": 35,
                    "bearing": 0,
                },
                "geo_timeline_collapsed": False,
                "geo_map_mode": "points",
                "geo_show_labels": False,
                "geo_annotations": annotations,
                "drawn_zones": [],
            }
        ],
        "source": "entities",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", type=uuid.UUID, required=True)
    parser.add_argument("--workspace-id", type=uuid.UUID)
    args = parser.parse_args()
    register_models()
    with Session(create_ontology_cli_engine()) as session:
        if args.workspace_id:
            workspace = session.get(NetworkWorkspace, args.workspace_id)
        else:
            workspace = session.exec(
                select(NetworkWorkspace)
                .where(NetworkWorkspace.project_id == args.project_id)
                .where(col(NetworkWorkspace.archived_at).is_(None))
                .order_by(col(NetworkWorkspace.updated_at).desc())
            ).first()
        if workspace is None or workspace.project_id != args.project_id:
            raise SystemExit("No matching network workspace exists for this project")
        workspace = ensure_working_copy(
            session,
            workspace,
            resource_kind=AssetKind.NETWORK_WORKSPACE.value,
            display_name=workspace.name,
        )
        state = _demo_state(workspace.id)
        record_asset_state_write(
            session,
            target_kind=AssetKind.NETWORK_WORKSPACE,
            target_id=workspace.id,
            project_id=workspace.project_id,
            tenant_id=workspace.tenant_id,
            actor_id=None,
            operation_type="seed_demo",
            tool_name="seed_operational_situation",
            unit_key="asset:whole",
            locator={},
            origin_class=ORIGIN_DETERMINISTIC_SYSTEM,
        )
        workspace.name = "Chicago operational situation"
        workspace.description = "Live service disruption investigation with typed map annotations."
        workspace.settings_json = state
        session.add(workspace)
        session.add(
            WorkspaceSnapshot(
                tenant_id=workspace.tenant_id,
                project_id=workspace.project_id,
                workspace_kind="network",
                workspace_id=workspace.id,
                state=state,
            )
        )
        project = session.get(Project, args.project_id)
        if project is None:
            raise SystemExit("Project is unavailable")
        course_count, resource_count = _seed_courses_of_action(session, project)
        session.commit()
        print(
            f"workspace={workspace.id} situation=Chicago operational situation "
            f"annotations=3 courses={course_count} resources={resource_count}"
        )


if __name__ == "__main__":
    main()
