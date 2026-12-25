"""Branch entity isolation, copy-on-write, and lineage contracts."""

from __future__ import annotations

from sqlmodel import Session, col, select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.assets.workspace_project_listing import list_project_assets
from backend.modules.ontology.operations import (
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)


def create_branch(
    session: Session,
    project: Project,
    name: str = "Working branch",
) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
    )
    session.add(branch)
    session.commit()
    session.refresh(branch)
    return branch


def create_entity(
    session: Session,
    project: Project,
    *,
    name: str,
    entity_type: str = "church",
) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        properties={},
    )
    session.add(entity)
    session.commit()
    session.refresh(entity)
    return entity


def draft_email_operation_type(session: Session, project: Project, admin_user: User):
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="church",
            display_name="Church",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "new",
                "states": [{"name": "new", "display_name": "New"}],
            },
        )
    )
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="email_draft",
            display_name="Email Draft",
        )
    )
    session.add(
        RelationshipTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="draft_for",
            display_name="Draft For",
            from_entity_type="email_draft",
            to_entity_type="church",
            cardinality="many_to_many",
        )
    )
    session.commit()
    return create_operation_type(
        session,
        project=project,
        name="draft_email",
        display_name="Draft email",
        target_entity_type="church",
        parameter_schema={
            "type": "object",
            "properties": {"subject": {"type": "string"}},
            "required": ["subject"],
        },
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="noop",
        effect_schema={
            "version": 1,
            "effects": [
                {
                    "kind": "create_entity",
                    "ref": "draft",
                    "entity_type": "email_draft",
                    "canonical_name": {"parameter": "subject"},
                    "properties": {"subject": {"parameter": "subject"}},
                },
                {
                    "kind": "create_relationship",
                    "relationship_type": "draft_for",
                    "from_ref": "created:draft",
                    "to_ref": "target",
                },
            ],
        },
        actor_id=admin_user.id,
    )


def run_draft_email(
    session: Session,
    admin_user: User,
    *,
    operation_type,
    target: Entity,
    subject: str,
) -> tuple[OntologyOperationRun, Entity]:
    run = create_operation_run(
        session,
        operation_type=operation_type,
        target_entity=target,
        parameters={"subject": subject},
        actor_id=admin_user.id,
        proposed_by_kind="agent",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    execute_operation_run(
        session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    session.commit()
    draft = session.exec(
        select(Entity).where(
            Entity.project_id == run.project_id,
            Entity.entity_type == "email_draft",
            Entity.canonical_name == subject,
        )
    ).one()
    return run, draft


def test_branch_entity_visibility_never_leaks_to_main(
    db_session: Session,
    project: Project,
) -> None:
    main = create_entity(db_session, project, name="Main Parish")
    branch = create_branch(db_session, project)
    with project_branch_scope(branch.id):
        branch_only = create_entity(db_session, project, name="Branch Parish")
        scoped = list_project_assets(
            db_session,
            project.id,
            kinds=[AssetKind.ENTITY],
            include_asset_details=False,
            include_thumbnails=False,
        )
        assert {row.id for row in scoped} == {main.id, branch_only.id}

    main_rows = list_project_assets(
        db_session,
        project.id,
        kinds=[AssetKind.ENTITY],
        include_asset_details=False,
        include_thumbnails=False,
    )
    assert {row.id for row in main_rows} == {main.id}


def test_branch_operation_copies_target_and_records_branch_lineage(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    operation_type = draft_email_operation_type(db_session, project, admin_user)
    main_target = create_entity(db_session, project, name="St Agnes")
    main_target_id = main_target.id
    branch = create_branch(db_session, project)

    with project_branch_scope(branch.id):
        run, draft = run_draft_email(
            db_session,
            admin_user,
            operation_type=operation_type,
            target=main_target,
            subject="Branch tour",
        )
        run_id = run.id
        working_target = db_session.exec(
            select(Entity)
            .where(Entity.project_id == project.id)
            .where(Entity.canonical_name == "St Agnes")
            .where(col(Entity.project_branch_id) == branch.id)
        ).one()
        edges = db_session.exec(
            select(AssetEdge)
            .where(AssetEdge.upstream_kind == AssetKind.ONTOLOGY_OPERATION.value)
            .where(AssetEdge.upstream_id == run.id)
            .where(AssetEdge.project_branch_id == branch.id)
        ).all()
        assert working_target.id != main_target_id
        assert draft.project_branch_id == branch.id
        assert len(edges) == 2

    db_session.expire_all()
    persisted_main = db_session.get(Entity, main_target_id)
    assert persisted_main is not None
    assert persisted_main.project_branch_id is None
    assert db_session.exec(select(AssetEdge).where(AssetEdge.upstream_id == run_id)).all() == []


__all__ = [
    "create_branch",
    "create_entity",
    "draft_email_operation_type",
    "run_draft_email",
]
