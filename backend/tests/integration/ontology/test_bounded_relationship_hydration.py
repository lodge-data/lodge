"""Bounded relationship reads retain full observations, governance and scope."""

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import select, text, update

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.logical_relationships import network_relationships_sql
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.relationship_type_definitions import (
    CARDINALITY_MANY_TO_MANY,
    RelationshipTypeDefinition,
)
from backend.models.knowledge.tabular_relationship_bundles import TabularRelationshipBundle
from backend.models.project_branches import ProjectBranch
from backend.modules.ontology.entity_survivors import survivor_ids
from backend.modules.ontology.read_models.relationship_hydration import (
    relationship_evidence_by_id,
    relationships_by_id,
)
from backend.modules.ontology.read_models.revision_entity_lookup import (
    canonical_endpoint_ids_for_relationship,
)
from backend.modules.ontology.resolution.manual_merge_batch import merge_entity_batch
from backend.tests.integration.network.network_bundled_fixtures import _seed
from backend.tests.support.database_roles import system_scope

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("on_branch", [False, True])
def test_merge_keeps_compact_relationship_bundles_and_reads_them_on_the_survivors(
    db_session, project, on_branch
):
    """A compact edge must survive merging either endpoint into a survivor.

    The bundles keep the endpoints their source rows named; readers present
    the edge between the survivors, so no observation is lost or rewritten.
    """

    branch_id = None
    if on_branch:
        branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="Merge")
        db_session.add(branch)
        db_session.flush()
        branch_id = branch.id
    source, victim, other, overlap, physical, bundled_id = _seed(db_session, project, branch_id)
    inherited_bundle = None
    if branch_id is not None:
        template = db_session.scalars(
            select(TabularRelationshipBundle)
            .where(TabularRelationshipBundle.project_branch_id == branch_id)
            .limit(1)
            .execution_options(include_all_project_branches=True)
        ).one()
        inherited_bundle = TabularRelationshipBundle(
            **{
                **template.model_dump(),
                "branch_scope_id": uuid.UUID(int=0),
                "bundle_id": uuid.uuid4(),
                "project_branch_id": None,
                "row_key": template.row_key + "-main",
            }
        )
        db_session.add(inherited_bundle)
        db_session.flush()

    db_session.add_all(
        RelationshipTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=name,
            display_name=name.title(),
            from_entity_type="person",
            to_entity_type="person",
            cardinality=CARDINALITY_MANY_TO_MANY,
        )
        for name in ("plays", "knows")
    )
    db_session.flush()
    with selected_branch_scope(branch_id):
        source_id, victim_id, other_id = source.id, victim.id, other.id
        overlap_id, physical_id = overlap.id, physical.id
        source_keeper = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name="Source keeper",
        )
        target_keeper = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name="Target keeper",
        )
        db_session.add_all([source_keeper, target_keeper])
        db_session.flush()
        for keeper, duplicate in ((source_keeper, source), (target_keeper, victim)):
            with system_scope(db_session):
                merge_entity_batch(
                    db_session,
                    project_id=project.id,
                    tenant_id=project.tenant_id,
                    keeper_entity_id=keeper.id,
                    duplicate_entity_ids=[duplicate.id],
                    actor_id=None,
                    canonical_name=None,
                    note="same person",
                )
        db_session.flush()
        db_session.expire_all()
        survivors = survivor_ids(
            db_session, project_id=project.id, entity_ids=[source_id, victim_id, other_id]
        )
        source_survivor, target_survivor = survivors[source_id], survivors[victim_id]
        assert source_survivor != source_id
        assert target_survivor != victim_id
        assert survivors[other_id] == other_id
        bundles = [
            bundle
            for bundle in db_session.scalars(
                select(TabularRelationshipBundle).execution_options(
                    include_all_project_branches=True
                )
            ).all()
            if bundle.project_branch_id == branch_id
        ]
        hydrated = relationships_by_id(
            db_session,
            [overlap_id, physical_id, bundled_id],
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
        endpoints = {
            relationship_id: canonical_endpoint_ids_for_relationship(db_session, relationship)
            for relationship_id, relationship in hydrated.items()
        }

    assert bundles
    # Stored observations are untouched: the merge rewrote no endpoint.
    assert {bundle.source_entity_id for bundle in bundles} == {source_id}
    assert all(len(bundle.target_entity_ids) == 2 for bundle in bundles)
    assert all(set(bundle.target_entity_ids) == {victim_id, other_id} for bundle in bundles)
    # Readers present the compact and the stored edges between the survivors.
    assert endpoints == {
        overlap_id: (source_survivor, target_survivor),
        physical_id: (target_survivor, other_id),
        bundled_id: (source_survivor, other_id),
    }
    if inherited_bundle is not None:
        db_session.refresh(inherited_bundle)
        assert inherited_bundle.source_entity_id == source_id
        assert victim_id in inherited_bundle.target_entity_ids


@pytest.mark.parametrize("on_branch", [False, True])
def test_bounded_relationships_match_full_reader_and_keep_every_evidence_row(
    db_session, project, on_branch
):
    branch_id = None
    if on_branch:
        branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="Selected")
        db_session.add(branch)
        db_session.flush()
        branch_id = branch.id
    _, _, _, overlap, physical, bundled_id = _seed(db_session, project, branch_id)
    with selected_branch_scope(branch_id):
        overlap_id, physical_id = overlap.id, physical.id
    sibling = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="Sibling")
    db_session.add(sibling)
    db_session.flush()
    sibling_source, *_ = _seed(db_session, project, sibling.id)
    with selected_branch_scope(sibling.id):
        sibling_source_id = sibling_source.id
    # A sibling's deterministic edge IDs can coincide with the selected branch.
    # Its observations must neither change bounds nor leak into evidence.
    with selected_branch_scope(sibling.id):
        changed = db_session.execute(
            update(TabularRelationshipBundle)
            .where(TabularRelationshipBundle.source_entity_id == sibling_source_id)
            .values(relationship_ids=[overlap_id, bundled_id])
        )
        assert changed.rowcount == 2
    db_session.commit()
    params = {
        "project_id": project.id,
        "tenant_id": project.tenant_id,
        "current_project_branch_id": branch_id,
        "relationship_ids": [overlap_id, physical_id, bundled_id, bundled_id, uuid.uuid4()],
    }
    with selected_branch_scope(branch_id):
        full = {
            row["id"]: dict(row)
            for row in db_session.execute(text(network_relationships_sql()), params).mappings()
        }
        bounded = {
            row["id"]: dict(row)
            for row in db_session.execute(
                text(network_relationships_sql(bounded_ids=True)), params
            ).mappings()
        }
        assert bounded == full
        assert set(bounded) == {overlap_id, physical_id, bundled_id}
        assert bounded[overlap_id]["valid_from"] == datetime(2026, 1, 1, tzinfo=UTC)
        assert bounded[overlap_id]["valid_to"] == datetime(2026, 3, 1, tzinfo=UTC)
        assert bounded[bundled_id]["valid_to"] is None
        assert bounded[bundled_id]["source_observation_count"] == 2
        rows = relationships_by_id(
            db_session,
            params["relationship_ids"],
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
        assert set(rows) == set(bounded)
        evidence = relationship_evidence_by_id(db_session, list(rows.values()))
        assert set(evidence) == {overlap_id, bundled_id}
        for contributions in evidence.values():
            assert len(contributions) == 2
            assert {row.project_branch_id for row in contributions} == {branch_id}
            assert {row.evidence_locator["row_key"] for row in contributions} == {
                "source-0",
                "source-1",
            }
        assert (
            list(
                db_session.execute(
                    text(network_relationships_sql(bounded_ids=True)),
                    {**params, "relationship_ids": []},
                )
            )
            == []
        )
        assert (
            list(
                db_session.execute(
                    text(network_relationships_sql(bounded_ids=True)),
                    {**params, "tenant_id": uuid.uuid4()},
                )
            )
            == []
        )
