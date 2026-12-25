"""Deletes the ORM flush never sees still reach the branch change ledger.

A branch row removed by a Core bulk DELETE or by a database ON DELETE CASCADE
is invisible to the write guard. Its ledger row kept saying ``created`` with
the fingerprint of a row that no longer existed: the branch could still commit
it, and merge then refused (or set aside) a change it could never promote.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.purge.core import purge_connector_ontology
from backend.core.ontology.purge.mapping import purge_tabular_mapping_outputs
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    tabular_relationship_projector_id,
)
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _columns,
    _datatable,
    _mapping,
)


@pytest.fixture
def branch(db_session: Session, project: Project) -> Iterator[ProjectBranch]:
    row = ProjectBranch(
        name="Working",
        project_id=project.id,
        tenant_id=project.tenant_id,
        clock_at=utcnow(),
    )
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)
    with selected_branch_scope(row.id):
        yield row


def _ledger(session: Session, branch: ProjectBranch, resource_id: uuid.UUID) -> ProjectBranchChange:
    return session.exec(
        select(ProjectBranchChange).where(
            col(ProjectBranchChange.branch_id) == branch.id,
            col(ProjectBranchChange.resource_id) == resource_id,
        )
    ).one()


def _exists(session: Session, model: Any, row_id: uuid.UUID) -> bool:
    found = session.exec(
        select(model.id)
        .where(col(model.id) == row_id)
        .execution_options(include_all_project_branches=True)
    ).first()
    return found is not None


def test_branch_mapping_purge_records_deleted_relationships(
    db_session: Session,
    project: Project,
    branch: ProjectBranch,
) -> None:
    table = _datatable(db_session, project, name="Seasons", columns=_columns("id", "team"))
    mapping = _mapping(
        db_session,
        table,
        entity_type="season",
        identity_columns=["id"],
        name_column="id",
    )
    season = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="season",
        canonical_name="2024-25",
        source_mapping_id=mapping.id,
    )
    team = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="team",
        canonical_name="Wisconsin",
    )
    db_session.add_all([season, team])
    db_session.flush()
    edge = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=season.id,
        to_entity_id=team.id,
        relationship_type="season_of_team",
        projector_id=tabular_relationship_projector_id(mapping.id),
    )
    db_session.add(edge)
    mapping.status = "retired"
    db_session.add(mapping)
    db_session.commit()
    edge_id, season_id, team_id = edge.id, season.id, team.id
    assert edge.project_branch_id == branch.id
    assert _ledger(db_session, branch, edge_id).change_type == "created"

    stats = purge_tabular_mapping_outputs(
        db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
        actor_id=None,
        dry_run=False,
    )
    db_session.commit()
    db_session.expire_all()

    assert stats.relationships_deleted == 1
    assert not _exists(db_session, EntityRelationship, edge_id)
    change = _ledger(db_session, branch, edge_id)
    assert change.change_type == "deleted"
    assert change.details["relationship_type"] == "season_of_team"
    assert change.details["from_entity_id"] == str(season_id)
    assert change.details["to_entity_id"] == str(team_id)


def test_branch_datatable_delete_records_its_cascaded_mappings(
    db_session: Session,
    project: Project,
    branch: ProjectBranch,
) -> None:
    table = _datatable(db_session, project, name="Ratings", columns=_columns("id", "rating"))
    mapping = _mapping(
        db_session,
        table,
        entity_type="rating",
        identity_columns=["id"],
        name_column="id",
    )
    table_id, mapping_id = table.id, mapping.id
    assert mapping.project_branch_id == branch.id
    assert _ledger(db_session, branch, mapping_id).change_type == "created"
    db_session.expunge(mapping)

    db_session.delete(db_session.get(DataTable, table_id))
    db_session.commit()
    db_session.expire_all()

    assert not _exists(db_session, TabularOntologyMapping, mapping_id)
    assert _ledger(db_session, branch, table_id).change_type == "deleted"
    assert _ledger(db_session, branch, mapping_id).change_type == "deleted"


def test_branch_table_purge_records_deleted_mappings_and_relationships(
    db_session: Session,
    project: Project,
    branch: ProjectBranch,
) -> None:
    table = _datatable(db_session, project, name="Games", columns=_columns("id", "team"))
    mapping = _mapping(
        db_session,
        table,
        entity_type="game",
        identity_columns=["id"],
        name_column="id",
    )
    game = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="game",
        canonical_name="Game 1",
    )
    team = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="team",
        canonical_name="Purdue",
    )
    db_session.add_all([game, team])
    db_session.flush()
    edge = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=game.id,
        to_entity_id=team.id,
        relationship_type="game_involves_team",
        source_asset_kind="datatable",
        source_asset_id=table.id,
    )
    db_session.add(edge)
    db_session.commit()
    edge_id, mapping_id = edge.id, mapping.id

    stats = purge_connector_ontology(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        document_ids=[],
        document_chunk_ids=[],
        datatable_ids=[table.id],
        dry_run=False,
    )
    db_session.commit()
    db_session.expire_all()

    assert stats.relationships_deleted == 1
    assert stats.tabular_mappings == 1
    assert not _exists(db_session, EntityRelationship, edge_id)
    assert not _exists(db_session, TabularOntologyMapping, mapping_id)
    assert _ledger(db_session, branch, edge_id).change_type == "deleted"
    assert _ledger(db_session, branch, mapping_id).change_type == "deleted"
