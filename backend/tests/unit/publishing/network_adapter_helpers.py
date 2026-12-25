from __future__ import annotations

import uuid

import pandas as pd
from sqlmodel import Session

from backend.core.network.projections import materialize_network_graph_projection
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.workspaces.network import NetworkWorkspace
from backend.models.workspaces.network_mappings import NetworkMapping
from backend.modules.assets import AssetKind
from backend.tests.unit.publishing.fixture_provenance import record_fixture_edit


def seed_node_table(session: Session, project: Project) -> DataTable:
    df = pd.DataFrame(
        {
            "person_id": [1, 2, 3, 4],
            "name": ["Alice", "Bob", "Carol", "Dan"],
            "dept": ["eng", "eng", "ops", "ops"],
            "salary": [100, 120, 90, 110],
        }
    )
    return create_table_from_dataframe(
        session=session,
        project_id=project.id,
        display_name="nodes",
        df=df,
        source_filename="nodes.csv",
    )


def seed_edge_table(session: Session, project: Project) -> DataTable:
    df = pd.DataFrame(
        {
            "src": [1, 1, 2, 3],
            "dst": [2, 3, 3, 4],
            "w": [5, 2, 7, 1],
        }
    )
    return create_table_from_dataframe(
        session=session,
        project_id=project.id,
        display_name="edges",
        df=df,
        source_filename="edges.csv",
    )


def seed_mapping(
    session: Session,
    project: Project,
    node_dt: DataTable,
    edge_dt: DataTable,
) -> NetworkMapping:
    mapping = NetworkMapping(
        id=uuid.uuid4(),
        project_id=project.id,
        display_name="Team network",
        node_table_id=node_dt.id,
        edge_table_id=edge_dt.id,
        node_id_col="person_id",
        node_label_col="name",
        edge_source_col="src",
        edge_target_col="dst",
        edge_weight_col="w",
        color_by_col="dept",
        size_by_col=None,
        shape_by_col=None,
        filters=[
            {"col": "dept", "type": "multi", "display_name": "Department"},
            {"col": "salary", "type": "range", "display_name": "Salary"},
        ],
    )
    session.add(mapping)
    session.commit()
    session.refresh(mapping)
    return mapping


def seed_entity_workspace(session: Session, project: Project) -> NetworkWorkspace:
    """Seed a small entity graph with a NetworkWorkspace pointing at it."""
    alice = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        canonical_name="Alice",
        entity_type="person",
        mention_count=3,
    )
    bob = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        canonical_name="Bob",
        entity_type="person",
        mention_count=2,
    )
    session.add_all([alice, bob])
    session.flush()
    rel = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=alice.id,
        to_entity_id=bob.id,
        relationship_type="knows",
    )
    session.add(rel)
    ws = NetworkWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Research network",
        source_type="entities",
        settings_json={"color_mode": "entity_type"},
    )
    session.add(ws)
    session.commit()
    materialize_network_graph_projection(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    session.commit()
    session.refresh(ws)
    return ws


def seed_mapping_workspace(
    session: Session,
    project: Project,
    mapping: NetworkMapping,
) -> NetworkWorkspace:
    ws = NetworkWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Team workspace",
        source_type="mapping",
        mapping_id=mapping.id,
    )
    session.add(ws)
    session.commit()
    session.refresh(ws)
    return ws


def record_network_workspace_edit(
    session: Session, project: Project, workspace: NetworkWorkspace
) -> None:
    record_fixture_edit(
        session,
        asset_kind=AssetKind.NETWORK_WORKSPACE,
        asset_id=workspace.id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )


def snapshot_as_owner(session: Session, project: Project, source_id: uuid.UUID) -> tuple[dict, str]:
    """Freeze a network as the project owner, the way the publish route does.

    A mapping-backed snapshot exports its tables' rows, so it is admitted as
    the publishing person on a session stamped with that person.
    """
    from backend.core.auth.base import AuthUser
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.core.publishing.network import NetworkPublishAdapter
    from backend.models.access.users import User

    owner = session.get(User, project.owner_id)
    assert owner is not None
    actor = AuthUser(
        user_id=str(owner.id),
        email=owner.email,
        display_name=owner.display_name or owner.email,
        is_admin=owner.is_admin,
        tenant_id=project.tenant_id,
    )
    session.commit()
    with tenant_scope(project.tenant_id), principal_scope(AccessPrincipal("user", str(owner.id))):
        return NetworkPublishAdapter().build_snapshot(
            session, source_id, project_id=project.id, actor=actor
        )
