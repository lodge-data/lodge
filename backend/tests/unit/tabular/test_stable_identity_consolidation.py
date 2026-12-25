from __future__ import annotations

import pytest
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.relationship_type_definitions import (
    CARDINALITY_MANY_TO_MANY,
    RelationshipTypeDefinition,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.read_models.revision_entity_lookup import (
    canonical_endpoint_ids_for_relationship,
)
from backend.modules.ontology.resolution.decision_errors import (
    InvalidResolutionDecisionError,
)
from backend.modules.ontology.resolution.stable_identity_consolidation import (
    apply_stable_identity_consolidation,
    plan_stable_identity_consolidation,
)
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.scripts.ontology.ontology_stable_identity_consolidate import main as consolidation_main
from backend.tests.unit.branches.test_tabular_materialization_branch_inherited_entities import (
    _coach_table_and_mapping,
)


@pytest.mark.usefixtures("acting_admin")
def test_stable_identity_consolidation_preserves_properties_and_rewires_edges(
    db_session: Session,
    project: Project,
) -> None:
    table, keeper_mapping = _coach_table_and_mapping(db_session, project)
    duplicate_mappings = [
        TabularOntologyMapping(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            version=version,
            status="active",
            name=f"Coach enrichment {version}",
            schema_fingerprint=keeper_mapping.schema_fingerprint,
            mapping_config=dict(keeper_mapping.mapping_config),
        )
        for version in (2, 3)
    ]
    db_session.add_all(duplicate_mappings)
    db_session.flush()
    keeper = _entity(project, keeper_mapping, {"roster_id": "C1", "school": "North"})
    profile = _entity(
        project,
        duplicate_mappings[0],
        {"roster_id": "C1", "research_summary": "Verified profile"},
    )
    evidence = _entity(
        project,
        duplicate_mappings[1],
        {"roster_id": "C1", "signal_count": 4},
    )
    research_case = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="research_case",
        canonical_name="C1 research",
        aliases=["C1 research"],
        properties={},
        mention_count=1,
    )
    db_session.add_all([keeper, profile, evidence, research_case])
    db_session.flush()
    db_session.add(
        RelationshipTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="has_research_case",
            display_name="Has research case",
            from_entity_type="coach",
            to_entity_type="research_case",
            cardinality=CARDINALITY_MANY_TO_MANY,
        )
    )
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=profile.id,
        to_entity_id=research_case.id,
        relationship_type="has_research_case",
        properties={},
    )
    db_session.add(relationship)
    db_session.commit()

    plan = plan_stable_identity_consolidation(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="coach",
        identity_property="roster_id",
        keeper_mapping_id=keeper_mapping.id,
        duplicate_mapping_ids=[mapping.id for mapping in duplicate_mappings],
        expected_identity_count=1,
        expected_duplicate_entity_count=2,
    )
    result = apply_stable_identity_consolidation(
        db_session,
        plan=plan,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        note="test repair",
    )
    db_session.commit()

    remaining = list(
        db_session.scalars(
            select(Entity).where(
                col(Entity.project_id) == project.id,
                col(Entity.entity_type) == "coach",
                col(Entity.archived_at).is_(None),
            )
        )
    )
    updated_relationship = db_session.get(EntityRelationship, relationship.id)
    assert result == {
        "entity_count": 1,
        "identity_count": 1,
        "merged_entity_count": 2,
        "duplicates_remaining": 0,
    }
    assert len(remaining) == 1
    assert remaining[0].id == keeper.id
    assert remaining[0].properties["school"] == "North"
    assert remaining[0].properties["research_summary"] == "Verified profile"
    assert remaining[0].properties["signal_count"] == 4
    # The edge stays on the profile that produced it; reads follow the merge.
    assert updated_relationship is not None
    assert updated_relationship.from_entity_id == profile.id
    assert canonical_endpoint_ids_for_relationship(db_session, updated_relationship) == (
        keeper.id,
        research_case.id,
    )


def test_stable_identity_consolidation_rejects_unkeyed_main_entity(
    db_session: Session,
    project: Project,
) -> None:
    table, keeper_mapping = _coach_table_and_mapping(db_session, project)
    duplicate_mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=2,
        status="active",
        name="Coach enrichment",
        schema_fingerprint=keeper_mapping.schema_fingerprint,
        mapping_config=dict(keeper_mapping.mapping_config),
    )
    db_session.add(duplicate_mapping)
    db_session.flush()
    db_session.add_all(
        [
            _entity(project, keeper_mapping, {"roster_id": "C1"}),
            _entity(project, duplicate_mapping, {"roster_id": "C1"}),
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="coach",
                canonical_name="Unkeyed coach",
                aliases=["Unkeyed coach"],
                properties={},
                mention_count=1,
            ),
        ]
    )
    db_session.commit()

    with pytest.raises(InvalidResolutionDecisionError, match="does not exactly match"):
        plan_stable_identity_consolidation(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="coach",
            identity_property="roster_id",
            keeper_mapping_id=keeper_mapping.id,
            duplicate_mapping_ids=[duplicate_mapping.id],
            expected_identity_count=1,
            expected_duplicate_entity_count=1,
        )


def test_stable_identity_consolidation_rejects_live_branch_overlays(
    db_session: Session,
    project: Project,
) -> None:
    table, keeper_mapping = _coach_table_and_mapping(db_session, project)
    duplicate_mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=2,
        status="active",
        name="Coach enrichment",
        schema_fingerprint=keeper_mapping.schema_fingerprint,
        mapping_config=dict(keeper_mapping.mapping_config),
    )
    db_session.add(duplicate_mapping)
    db_session.flush()
    keeper = _entity(project, keeper_mapping, {"roster_id": "C1"})
    duplicate = _entity(project, duplicate_mapping, {"roster_id": "C1"})
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="active-coach-edit",
    )
    db_session.add_all([keeper, duplicate, branch])
    db_session.commit()

    with selected_branch_scope(branch.id):
        ensure_working_copy(
            db_session,
            keeper,
            resource_kind="entity",
            display_name=keeper.canonical_name,
        )
        db_session.commit()

    with pytest.raises(InvalidResolutionDecisionError, match="live branch entity overlays"):
        plan_stable_identity_consolidation(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="coach",
            identity_property="roster_id",
            keeper_mapping_id=keeper_mapping.id,
            duplicate_mapping_ids=[duplicate_mapping.id],
            expected_identity_count=1,
            expected_duplicate_entity_count=1,
        )


def test_stable_identity_consolidation_apply_requires_actor_id() -> None:
    assert (
        consolidation_main(
            [
                "--project-id",
                "00000000-0000-0000-0000-000000000001",
                "--entity-type",
                "athlete",
                "--identity-property",
                "roster_id",
                "--keeper-mapping-id",
                "00000000-0000-0000-0000-000000000002",
                "--duplicate-mapping-id",
                "00000000-0000-0000-0000-000000000003",
                "--expected-identity-count",
                "204",
                "--expected-duplicate-entity-count",
                "204",
                "--apply",
            ]
        )
        == 2
    )


def _entity(
    project: Project,
    mapping: TabularOntologyMapping,
    properties: dict[str, object],
) -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="coach",
        canonical_name="Coach One",
        aliases=["Coach One"],
        properties=properties,
        mention_count=1,
        source_mapping_id=mapping.id,
    )
