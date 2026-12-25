from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations.runtime_view import build_operations_runtime


def _type(project: Project, name: str) -> EntityTypeDefinition:
    return EntityTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        display_name=name.title(),
        icon="route" if name == "route" else "package",
        stratum=STRATUM_OPERATIONAL,
        operational_config={"enabled": True, "initial_state": "active", "states": []},
    )


def _entity(session: Session, project: Project, entity_type: str, index: int) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=f"{entity_type.title()} {index}",
        properties={},
    )
    session.add(entity)
    return entity


def test_runtime_type_counts_are_not_limited_to_selected_tab(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    entity_types = [_type(project, "route"), _type(project, "shipment")]
    db_session.add_all(entity_types)
    for index in range(3):
        _entity(db_session, project, "route", index)
    for index in range(2):
        _entity(db_session, project, "shipment", index)
    db_session.commit()

    # Counts are aggregates over what the reading person may aggregate.
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        runtime = build_operations_runtime(
            db_session,
            project=project,
            entity_types=entity_types,
            entity_type="route",
            limit=1,
        )

    assert [(row.name, row.loaded_count) for row in runtime.object_types] == [
        ("route", 3),
        ("shipment", 2),
    ]
    assert [row.icon for row in runtime.object_types] == ["route", "package"]
    assert len(runtime.objects) == 1
    assert runtime.objects[0].entity_type == "route"
    assert runtime.truncated is True


def test_runtime_type_counts_aggregates_open_and_pending_runs_per_type(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    entity_types = [_type(project, "route"), _type(project, "shipment")]
    db_session.add_all(entity_types)
    routes = [_entity(db_session, project, "route", index) for index in range(3)]
    for index in range(2):
        _entity(db_session, project, "shipment", index)
    op_type = OntologyOperationTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="dispatch_route",
        display_name="Dispatch Route",
        target_entity_type="route",
        execution_adapter="noop",
    )
    db_session.add(op_type)
    db_session.flush()
    for target, status in (
        (routes[0], "pending_approval"),
        (routes[0], "approved"),
        (routes[0], "succeeded"),
        (routes[1], "pending_approval"),
    ):
        db_session.add(
            OntologyOperationRun(
                tenant_id=project.tenant_id,
                project_id=project.id,
                operation_type_id=op_type.id,
                target_entity_id=target.id,
                status=status,
            )
        )
    db_session.commit()

    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        runtime = build_operations_runtime(
            db_session,
            project=project,
            entity_types=entity_types,
            entity_type="route",
            limit=10,
        )

    counts = {
        row.name: (row.loaded_count, row.open_operation_count, row.pending_approval_count)
        for row in runtime.object_types
    }
    assert counts == {
        "route": (3, 3, 2),
        "shipment": (2, 0, 0),
    }
