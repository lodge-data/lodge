"""Relationship facts reach Main through a full merge, on stable Main identities.

Each scenario builds a branch, commits it and merges it through the worker
path, then checks Main through the one visibility rule (``is_main_owned``).
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.branch_visibility import is_main_owned
from backend.core.ontology.registry.repointing import repoint_relationship_dependents
from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.knowledge.tabular_relationship_assertions import (
    TabularRelationshipAssertion,
)
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.tests.integration.branches.branch_merge_helpers import (
    commit_everything,
    edit_main_entity,
    graph_entity,
    materialization_run,
    merge,
    new_branch,
    raw_label,
    stats_mapping,
)

pytestmark = pytest.mark.integration


def test_relationship_facts_on_working_copies_point_at_main_rows(
    db_session: Session, project: Project
) -> None:
    logical_from = graph_entity(project, "Logical source")
    logical_to = graph_entity(project, "Logical target")
    db_session.add_all([logical_from, logical_to])
    db_session.commit()
    branch = new_branch(db_session, project)
    with selected_branch_scope(branch.id):
        physical_from = edit_main_entity(db_session, logical_from, side="from")
        physical_to = edit_main_entity(db_session, logical_to, side="to")
        projection_run = OntologyProjectionRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            source_asset_kind="datatable",
            source_asset_id=project.id,
            projector_id="tabular_relationship:test",
            write_scope="tabular:test:relationships",
        )
        db_session.add(projection_run)
        db_session.flush()
        relationship = EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            from_entity_id=physical_from.id,
            to_entity_id=physical_to.id,
            relationship_type="knows",
            properties={},
            source_locator={"url": "https://example.test/knows"},
            projection_run_id=projection_run.id,
        )
        db_session.add(relationship)
        db_session.flush()
        contribution = OntologyRelationshipContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            source_asset_kind="datatable",
            source_asset_id=project.id,
            contribution_key="row-1:knows",
            relationship_type="knows",
            from_entity_id=physical_from.id,
            to_entity_id=physical_to.id,
            relationship_id=relationship.id,
            projection_run_id=projection_run.id,
            projector_id="tabular_relationship:test",
            write_scope="tabular:test:relationships",
        )
        db_session.add(contribution)
        db_session.commit()
        commit_everything(db_session, branch)

    merge(db_session, branch)

    merged = db_session.get(EntityRelationship, relationship.id)
    merged_contribution = db_session.get(OntologyRelationshipContribution, contribution.id)
    assert is_main_owned(merged, db_session)
    assert is_main_owned(merged_contribution, db_session)
    assert (merged.from_entity_id, merged.to_entity_id) == (logical_from.id, logical_to.id)
    assert (merged_contribution.from_entity_id, merged_contribution.to_entity_id) == (
        logical_from.id,
        logical_to.id,
    )
    assert raw_label(db_session, "ontology_projection_runs", projection_run.id) is None


def test_a_compact_assertion_follows_its_repointed_relationship_to_main(
    db_session: Session, project: Project
) -> None:
    table, mapping = stats_mapping(db_session, project)
    branch = new_branch(db_session, project)
    with selected_branch_scope(branch.id):
        source = graph_entity(project, "Source", project_branch_id=branch.id)
        target = graph_entity(project, "Target", project_branch_id=branch.id)
        db_session.add_all([source, target])
        db_session.flush()
        projection_run = OntologyProjectionRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            source_asset_kind="datatable",
            source_asset_id=table.id,
            projector_id=f"tabular_relationship_join:{mapping.id}",
            write_scope=f"tabular_relationship_join:{mapping.id}",
        )
        tabular_run = materialization_run(project, branch, table, mapping)
        db_session.add_all([projection_run, tabular_run])
        db_session.flush()

        def relationship(kind: str) -> EntityRelationship:
            return EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=branch.id,
                from_entity_id=source.id,
                to_entity_id=target.id,
                relationship_type=kind,
                properties={},
                source_locator={"url": f"https://example.test/{kind}"},
                projection_run_id=projection_run.id,
            )

        duplicate = relationship("knows")
        source_row = EntityTabularContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            materialization_run_id=tabular_run.id,
            entity_id=source.id,
            row_key="row-1",
            source_columns={"target": "Target"},
            identity_values={"id": "source"},
            projection_run_id=projection_run.id,
            source_asset_kind="datatable",
            source_asset_id=table.id,
        )
        db_session.add_all([duplicate, source_row])
        db_session.flush()
        assertion = TabularRelationshipAssertion(
            branch_scope_id=branch.id,
            project_branch_id=branch.id,
            assertion_id=uuid.uuid4(),
            evidence_id=uuid.uuid4(),
            contribution_key="branch-compact-assertion",
            entity_tabular_contribution_id=source_row.id,
            relationship_id=duplicate.id,
            source_columns=["target"],
        )
        db_session.add(assertion)
        db_session.flush()
        keeper = relationship("works_with")
        db_session.add(keeper)
        db_session.flush()
        repoint_relationship_dependents(
            db_session, from_relationship_id=duplicate.id, to_relationship_id=keeper.id
        )
        db_session.delete(duplicate)
        db_session.commit()
        commit_everything(db_session, branch)

    merge(db_session, branch)

    merged = db_session.exec(
        select(TabularRelationshipAssertion)
        .where(TabularRelationshipAssertion.assertion_id == assertion.assertion_id)
        .execution_options(include_all_project_branches=True)
    ).one()
    assert is_main_owned(merged, db_session)
    assert merged.relationship_id == keeper.id
    assert is_main_owned(db_session.get(EntityRelationship, keeper.id), db_session)
    assert is_main_owned(db_session.get(EntityTabularContribution, source_row.id), db_session)
