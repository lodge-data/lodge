"""Python-side ownership checks treat a merged branch's rows as Main's.

A merge makes a branch a member of Main: its rows of the layered tables keep
``project_branch_id = <branch>`` (docs/architecture/project-branch-layered-main.md). Every
check below used to read that label raw, so a merged Main entity was treated
as another branch's: its state was stamped with the member's label (a write
into a read-only branch), and re-ingest wrote a second contribution beside it.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text, update
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.branch_visibility import (
    is_main_label,
    is_owned_by,
    owned_by_dml_clause,
    owned_by_label_clause,
    owner_of,
    owner_of_label,
    same_owner_clause,
)
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyObjectState,
    OntologyObjectStateTransition,
)
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.models.projects.projects import Project
from backend.modules.ontology.operations.object_state import ensure_object_state
from backend.modules.ontology.operations.object_state_bulk import enter_initial_states
from backend.modules.ontology.tabular_mapping.materialization.existing_contributions import (
    ExistingContributionRef,
    contribution_id_for_scope,
)
from backend.tests.unit.branches.test_main_membership_visibility import _branch, _insert_value, _join_main
from backend.tests.unit.misc.test_object_lifecycle_view import _seed

pytestmark = pytest.mark.unit


def _relabel(session: Session, entity: Entity, label: uuid.UUID) -> None:
    # Raw SQL: this is what a merged branch's row looks like, not a write path.
    session.exec(
        text("UPDATE entities SET project_branch_id = :label WHERE id = :id").bindparams(
            label=label, id=entity.id
        )
    )
    session.refresh(entity)


@pytest.fixture
def merged(db_session: Session, project: Project):
    member = _branch(db_session, project, "merged")
    _join_main(db_session, project, member)
    other = _branch(db_session, project, "open")
    return member, other


def test_owner_helpers_name_main_for_a_member_label(
    db_session: Session, project: Project, merged
) -> None:
    member, other = merged
    entity = _seed(db_session, project)
    _relabel(db_session, entity, member.id)

    assert owner_of(entity, db_session) is None
    assert is_owned_by(entity, None, db_session)
    assert owner_of_label(member.id, table="entities", session=db_session) is None
    assert owner_of_label(other.id, table="entities", session=db_session) == other.id
    assert is_main_label(member.id, table="entities", session=db_session)
    # Only layered tables have members: a run carrying the label is still the branch's.
    assert owner_of_label(member.id, table="ontology_operation_runs", session=db_session) == (
        member.id
    )


def test_initial_state_of_a_merged_entity_is_written_as_main(
    db_session: Session, project: Project, merged
) -> None:
    member, _other = merged
    entity = _seed(db_session, project)
    _relabel(db_session, entity, member.id)

    with selected_branch_scope(None):
        state = ensure_object_state(db_session, entity)
    db_session.flush()

    assert state.project_branch_id is None
    transition = db_session.exec(
        select(OntologyObjectStateTransition).where(
            col(OntologyObjectStateTransition.entity_id) == entity.id
        )
    ).one()
    assert transition.project_branch_id is None


def test_bulk_initial_state_of_a_merged_entity_is_written_as_main(
    db_session: Session, project: Project, merged
) -> None:
    member, _other = merged
    entity = _seed(db_session, project)
    _relabel(db_session, entity, member.id)

    with selected_branch_scope(None):
        entered = enter_initial_states(
            db_session,
            entity_ids=[entity.id],
            project_id=project.id,
            tenant_id=project.tenant_id,
            initial_state="drafting",
        )

    assert entered == 1
    labels = db_session.exec(
        select(OntologyObjectState.project_branch_id).where(
            col(OntologyObjectState.entity_id) == entity.id
        )
    ).all()
    assert labels == [None]


def test_main_ingest_reuses_a_merged_contribution_instead_of_writing_a_twin(
    db_session: Session, merged
) -> None:
    member, other = merged
    mapping_id = uuid.uuid4()

    def prior(label: uuid.UUID) -> ExistingContributionRef:
        return ExistingContributionRef(
            row_key="k",
            entity_id=uuid.uuid4(),
            id=uuid.uuid4(),
            mapping_id=mapping_id,
            project_branch_id=label,
        )

    merged_prior = prior(member.id)
    assert (
        contribution_id_for_scope(
            merged_prior, mapping_id=mapping_id, project_branch_id=None, session=db_session
        )
        == merged_prior.id
    )
    open_prior = prior(other.id)
    assert (
        contribution_id_for_scope(
            open_prior, mapping_id=mapping_id, project_branch_id=None, session=db_session
        )
        != open_prior.id
    )


def test_same_owner_clause_joins_a_merged_fact_to_its_main_entity(
    db_session: Session, project: Project, merged
) -> None:
    member, other = merged
    entity = _seed(db_session, project)
    merged_fact = _insert_value(
        db_session, project, entity, owner=member.id, name="height", value="2m"
    )
    _insert_value(db_session, project, entity, owner=other.id, name="weight", value="90kg")

    joined = db_session.exec(
        select(OntologyPropertyValue.id)
        .join(Entity, col(Entity.id) == col(OntologyPropertyValue.entity_id))
        .where(same_owner_clause(OntologyPropertyValue, Entity))
        .execution_options(include_all_project_branches=True)
    ).all()

    assert joined == [merged_fact]


def test_owned_by_dml_clause_updates_merged_rows_on_main(
    db_session: Session, project: Project, merged
) -> None:
    member, other = merged
    entity = _seed(db_session, project)
    merged_fact = _insert_value(
        db_session, project, entity, owner=member.id, name="height", value="2m"
    )
    other_fact = _insert_value(
        db_session, project, entity, owner=other.id, name="weight", value="90kg"
    )

    with selected_branch_scope(None):
        db_session.exec(
            update(OntologyPropertyValue)
            .where(
                col(OntologyPropertyValue.entity_id) == entity.id,
                owned_by_dml_clause(OntologyPropertyValue, None, db_session),
            )
            .values(value_text="seen")
        )

    rows = dict(
        db_session.exec(
            select(OntologyPropertyValue.id, OntologyPropertyValue.value_text)
            .where(col(OntologyPropertyValue.entity_id) == entity.id)
            .execution_options(include_all_project_branches=True)
        ).all()
    )
    assert rows[merged_fact] == "seen"
    assert rows[other_fact] == "90kg"


def test_owned_by_label_clause_reads_a_member_label_as_main(
    db_session: Session, project: Project, merged
) -> None:
    member, other = merged
    entity = _seed(db_session, project)
    main_fact = _insert_value(db_session, project, entity, owner=None, name="team", value="A")
    merged_fact = _insert_value(
        db_session, project, entity, owner=member.id, name="height", value="2m"
    )
    other_fact = _insert_value(
        db_session, project, entity, owner=other.id, name="weight", value="90kg"
    )

    def owned_by(label: uuid.UUID | None) -> set[uuid.UUID]:
        return set(
            db_session.exec(
                select(OntologyPropertyValue.id)
                .where(
                    col(OntologyPropertyValue.entity_id) == entity.id,
                    owned_by_label_clause(OntologyPropertyValue, label),
                )
                .execution_options(include_all_project_branches=True)
            ).all()
        )

    assert owned_by(member.id) == {main_fact, merged_fact}
    assert owned_by(None) == {main_fact, merged_fact}
    assert owned_by(other.id) == {other_fact}
