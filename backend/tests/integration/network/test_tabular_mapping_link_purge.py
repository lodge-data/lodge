"""Links-only mapping purge removes relationships and leaves every record alone."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta

import pytest
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.purge.mapping_links import purge_tabular_mapping_links
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_resolution_decisions import (
    EntityMergeHistory,
    EntityResolutionDecision,
)
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.project_branches import ProjectBranchChange
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.tabular_ontology_purge import TabularOntologyMappingPurgeRun
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    tabular_relationship_projector_id,
)
from backend.modules.ontology.tabular_mapping.purge_runs import enqueue_mapping_purge_run
from backend.tests.integration.branches.branch_merge_helpers import new_branch
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _columns,
    _datatable,
    _mapping,
)


@dataclass(frozen=True)
class LinkPurgeWorld:
    retired: TabularOntologyMapping
    replacement: TabularOntologyMapping
    coach_id: uuid.UUID
    sole_edge_id: uuid.UUID
    shared_edge_id: uuid.UUID
    retired_entity_row_id: uuid.UUID
    retired_edge_row_id: uuid.UUID
    retired_shared_contribution_id: uuid.UUID
    replacement_shared_contribution_id: uuid.UUID
    entity_provenance_id: uuid.UUID
    decision_id: uuid.UUID
    merge_history_id: uuid.UUID


def _materialization(session: Session, mapping: TabularOntologyMapping) -> uuid.UUID:
    run = TabularOntologyMaterializationRun(
        tenant_id=mapping.tenant_id,
        project_id=mapping.project_id,
        datatable_id=mapping.datatable_id,
        mapping_id=mapping.id,
        schema_fingerprint=mapping.schema_fingerprint,
        status="completed",
    )
    session.add(run)
    session.flush()
    return run.id


def _tabular_row(
    mapping: TabularOntologyMapping,
    run_id: uuid.UUID,
    row_key: str,
    *,
    entity_id: uuid.UUID | None = None,
    relationship_id: uuid.UUID | None = None,
) -> EntityTabularContribution:
    return EntityTabularContribution(
        tenant_id=mapping.tenant_id,
        project_id=mapping.project_id,
        datatable_id=mapping.datatable_id,
        mapping_id=mapping.id,
        materialization_run_id=run_id,
        entity_id=entity_id,
        relationship_id=relationship_id,
        row_key=row_key,
        source_columns={},
        identity_values={},
    )


def _relationship_contribution(
    project: Project,
    mapping: TabularOntologyMapping,
    edge: EntityRelationship,
    key: str,
) -> OntologyRelationshipContribution:
    projector = tabular_relationship_projector_id(mapping.id)
    return OntologyRelationshipContribution(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind="datatable",
        source_asset_id=mapping.datatable_id,
        contribution_key=key,
        relationship_type=edge.relationship_type,
        from_entity_id=edge.from_entity_id,
        to_entity_id=edge.to_entity_id,
        relationship_id=edge.id,
        projector_id=projector,
        write_scope=projector,
    )


def _world(session: Session, project: Project) -> LinkPurgeWorld:
    table = _datatable(session, project, name="Staff", columns=_columns("id", "name"))
    retired = _mapping(
        session,
        table,
        entity_type="person",
        identity_columns=["name"],
        name_column="name",
        version=1,
    )
    replacement = _mapping(
        session,
        table,
        entity_type="person",
        identity_columns=["id"],
        name_column="name",
        version=2,
    )
    retired.status = "superseded"
    session.add(retired)
    retired_run = _materialization(session, retired)
    replacement_run = _materialization(session, replacement)

    def entity(name: str, mapping: TabularOntologyMapping) -> Entity:
        row = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name=name,
            source_mapping_id=mapping.id,
        )
        session.add(row)
        return row

    coach = entity("Coach", retired)
    first = entity("First Athlete", replacement)
    second = entity("Second Athlete", replacement)
    session.flush()

    def edge(target: Entity) -> EntityRelationship:
        row = EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=coach.id,
            to_entity_id=target.id,
            relationship_type="manages",
            projector_id=tabular_relationship_projector_id(retired.id),
        )
        session.add(row)
        return row

    sole_edge = edge(first)
    shared_edge = edge(second)
    session.flush()

    retired_entity_row = _tabular_row(retired, retired_run, "coach", entity_id=coach.id)
    replacement_entity_row = _tabular_row(
        replacement, replacement_run, "coach-new", entity_id=coach.id
    )
    retired_edge_row = _tabular_row(
        retired, retired_run, "coach-first", relationship_id=sole_edge.id
    )
    session.add_all([retired_entity_row, replacement_entity_row, retired_edge_row])
    retired_sole = _relationship_contribution(project, retired, sole_edge, "old-first")
    retired_shared = _relationship_contribution(project, retired, shared_edge, "old-second")
    replacement_shared = _relationship_contribution(project, replacement, shared_edge, "new-second")
    session.add_all([retired_sole, retired_shared, replacement_shared])
    session.flush()

    entity_provenance = OntologyPropertyProvenance(
        tenant_id=project.tenant_id,
        project_id=project.id,
        target_kind="entity_property",
        entity_id=coach.id,
        property_name="title",
        value_fingerprint="title",
        value_type="string",
        source_kind="datatable",
        source_id=table.id,
        mapping_id=retired.id,
        entity_tabular_contribution_id=retired_entity_row.id,
    )
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        pair_key=f"{coach.id}:{first.id}",
        source_entity_id=coach.id,
        candidate_entity_id=first.id,
        source_kind="name_abbreviation",
        evidence_label="name",
        evidence_value="Coach",
    )
    merge = EntityMergeHistory(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        keeper_entity_id=coach.id,
        retired_entity_id=uuid.uuid4(),
        merged_at=utcnow(),
    )
    session.add_all([entity_provenance, decision, merge])
    session.commit()
    return LinkPurgeWorld(
        retired=retired,
        replacement=replacement,
        coach_id=coach.id,
        sole_edge_id=sole_edge.id,
        shared_edge_id=shared_edge.id,
        retired_entity_row_id=retired_entity_row.id,
        retired_edge_row_id=retired_edge_row.id,
        retired_shared_contribution_id=retired_shared.id,
        replacement_shared_contribution_id=replacement_shared.id,
        entity_provenance_id=entity_provenance.id,
        decision_id=decision.id,
        merge_history_id=merge.id,
    )


def _purge(session: Session, project: Project, world: LinkPurgeWorld, *, dry_run: bool):
    return purge_tabular_mapping_links(
        session,
        mapping=world.retired,
        tenant_id=project.tenant_id,
        actor_id=None,
        dry_run=dry_run,
    )


def test_link_purge_preview_counts_without_changing_anything(
    db_session: Session, project: Project
) -> None:
    world = _world(db_session, project)

    preview = _purge(db_session, project, world, dry_run=True)

    assert preview.relationships_deleted == 1
    assert preview.relationships_kept == 1
    assert preview.relationship_contributions == 2
    assert db_session.get(EntityRelationship, world.sole_edge_id) is not None
    assert db_session.get(EntityTabularContribution, world.retired_edge_row_id) is not None


def test_link_only_this_mapping_supports_is_removed(db_session: Session, project: Project) -> None:
    world = _world(db_session, project)

    _purge(db_session, project, world, dry_run=False)
    db_session.commit()
    db_session.expire_all()

    assert db_session.get(EntityRelationship, world.sole_edge_id) is None
    assert db_session.get(EntityTabularContribution, world.retired_edge_row_id) is None
    remaining_retired_contributions = db_session.exec(
        select(OntologyRelationshipContribution.id).where(
            col(OntologyRelationshipContribution.projector_id)
            == tabular_relationship_projector_id(world.retired.id)
        )
    ).all()
    assert remaining_retired_contributions == []


def test_shared_link_keeps_its_row_and_loses_only_this_mapping(
    db_session: Session, project: Project
) -> None:
    world = _world(db_session, project)

    _purge(db_session, project, world, dry_run=False)
    db_session.commit()
    db_session.expire_all()

    shared = db_session.get(EntityRelationship, world.shared_edge_id)
    assert shared is not None
    assert shared.projector_id == tabular_relationship_projector_id(world.replacement.id)
    assert (
        db_session.get(OntologyRelationshipContribution, world.retired_shared_contribution_id)
        is None
    )
    assert (
        db_session.get(OntologyRelationshipContribution, world.replacement_shared_contribution_id)
        is not None
    )


def test_link_purge_leaves_records_and_their_history_untouched(
    db_session: Session, project: Project
) -> None:
    world = _world(db_session, project)

    _purge(db_session, project, world, dry_run=False)
    db_session.commit()
    db_session.expire_all()

    coach = db_session.get(Entity, world.coach_id)
    assert coach is not None
    assert coach.archived_at is None
    assert coach.source_mapping_id == world.retired.id
    assert db_session.get(EntityTabularContribution, world.retired_entity_row_id) is not None
    assert db_session.get(OntologyPropertyProvenance, world.entity_provenance_id) is not None
    assert db_session.get(EntityResolutionDecision, world.decision_id) is not None
    assert db_session.get(EntityMergeHistory, world.merge_history_id) is not None
    mapping = db_session.get(TabularOntologyMapping, world.retired.id)
    assert mapping is not None
    assert mapping.status == "superseded"


def test_link_purge_refuses_a_main_mapping_from_a_project_branch(
    db_session: Session, project: Project
) -> None:
    world = _world(db_session, project)
    branch = new_branch(db_session, project)

    with selected_branch_scope(branch.id):
        with pytest.raises(ValueError, match="belong to Main"):
            _purge(db_session, project, world, dry_run=True)

    db_session.expire_all()
    assert db_session.get(EntityRelationship, world.sole_edge_id) is not None


def _completed_preview(
    session: Session, mapping: TabularOntologyMapping, *, scope: str
) -> TabularOntologyMappingPurgeRun:
    preview = TabularOntologyMappingPurgeRun(
        tenant_id=mapping.tenant_id,
        project_id=mapping.project_id,
        mapping_id=mapping.id,
        datatable_id=mapping.datatable_id,
        mapping_name=mapping.name,
        dry_run=True,
        scope=scope,
        status="completed",
        stage="completed",
        completed_at=utcnow(),
    )
    session.add(preview)
    session.flush()
    return preview


def test_destructive_link_purge_requires_a_links_preview(
    db_session: Session, project: Project
) -> None:
    world = _world(db_session, project)
    full_preview = _completed_preview(db_session, world.retired, scope="all")

    with pytest.raises(ValueError, match="different purge scope"):
        enqueue_mapping_purge_run(
            db_session,
            mapping=world.retired,
            tenant_id=project.tenant_id,
            actor_id=None,
            dry_run=False,
            scope="links",
            confirm_mapping_name=world.retired.name,
            preview_run_id=full_preview.id,
        )

    links_preview = _completed_preview(db_session, world.retired, scope="links")
    run = enqueue_mapping_purge_run(
        db_session,
        mapping=world.retired,
        tenant_id=project.tenant_id,
        actor_id=None,
        dry_run=False,
        scope="links",
        confirm_mapping_name=world.retired.name,
        preview_run_id=links_preview.id,
    )
    assert run.scope == "links"
    assert run.preview_run_id == links_preview.id


def test_full_purge_preview_goes_stale_after_a_link_purge(
    db_session: Session, project: Project
) -> None:
    world = _world(db_session, project)
    full_preview = _completed_preview(db_session, world.retired, scope="all")
    finished_link_purge = _completed_preview(db_session, world.retired, scope="links")
    finished_link_purge.dry_run = False
    finished_link_purge.completed_at = full_preview.completed_at + timedelta(seconds=1)
    db_session.add(finished_link_purge)
    db_session.flush()

    with pytest.raises(ValueError, match="changed after this preview"):
        enqueue_mapping_purge_run(
            db_session,
            mapping=world.retired,
            tenant_id=project.tenant_id,
            actor_id=None,
            dry_run=False,
            scope="all",
            confirm_mapping_name=world.retired.name,
            preview_run_id=full_preview.id,
        )


def test_unknown_purge_scope_is_refused(db_session: Session, project: Project) -> None:
    world = _world(db_session, project)

    with pytest.raises(ValueError, match="Unknown purge scope"):
        enqueue_mapping_purge_run(
            db_session,
            mapping=world.retired,
            tenant_id=project.tenant_id,
            actor_id=None,
            dry_run=True,
            scope="entities",
        )


def test_branch_link_purge_removes_only_the_branch_link_and_records_it(
    db_session: Session, project: Project
) -> None:
    branch = new_branch(db_session, project)
    with selected_branch_scope(branch.id):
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
        edge_id, season_id = edge.id, season.id
        assert edge.project_branch_id == branch.id

        stats = purge_tabular_mapping_links(
            db_session,
            mapping=mapping,
            tenant_id=project.tenant_id,
            actor_id=None,
            dry_run=False,
        )
        db_session.commit()
        db_session.expire_all()

        assert stats.relationships_deleted == 1
        change = db_session.exec(
            select(ProjectBranchChange).where(
                col(ProjectBranchChange.branch_id) == branch.id,
                col(ProjectBranchChange.resource_id) == edge_id,
            )
        ).one()
        assert change.change_type == "deleted"
        season_row = db_session.get(Entity, season_id)
        assert season_row is not None
        assert season_row.archived_at is None

    gone = db_session.exec(
        select(EntityRelationship.id)
        .where(col(EntityRelationship.id) == edge_id)
        .execution_options(include_all_project_branches=True)
    ).first()
    assert gone is None
