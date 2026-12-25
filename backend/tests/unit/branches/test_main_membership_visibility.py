"""A branch recorded in project_main_members contributes its merge-in-place rows to Main.

These are the P2 guarantees of merge by membership
(docs/architecture/project-branch-membership-merge.md): reads, guards and upserts treat a
member's property values as Main's, while every other branch stays isolated.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text, update
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import BranchScopeViolation, selected_branch_scope
from backend.core.ontology.branch_visibility import is_main_owned, main_member_ids
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.models.project_branches import (
    ProjectBranchMergeRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.property_values.scope import (
    visible_property_clause,
    visible_property_sql,
)
from backend.modules.project_branches.adoption_triggers import install_adoption_triggers
from backend.tests.support.main_membership import create_branch as _branch
from backend.tests.support.main_membership import join_main as _join_main
from backend.tests.support.owner_privileges import schema_owner


def _insert_value(
    session: Session,
    project: Project,
    entity: Entity,
    *,
    owner: uuid.UUID | None,
    name: str,
    value: str,
) -> uuid.UUID:
    row_id = uuid.uuid4()
    # Raw SQL: seeding a branch's rows from Main scope must bypass the guards.
    session.exec(
        text(
            """
            INSERT INTO ontology_property_values
                (id, created_at, updated_at, tenant_id, project_id, project_branch_id,
                 target_kind, entity_id, property_name, value_type, raw_text,
                 value_text, parse_status)
            VALUES (:id, now(), now(), :tenant, :project, :owner, 'entity', :entity,
                    :name, 'string', :value, :value, 'parsed')
            """
        ).bindparams(
            id=row_id,
            tenant=project.tenant_id,
            project=project.id,
            owner=owner,
            entity=entity.id,
            name=name,
            value=value,
        )
    )
    return row_id


@pytest.fixture
def world(db_session: Session, project: Project):
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="player",
        canonical_name="Player",
    )
    db_session.add(entity)
    db_session.flush()
    merged = _branch(db_session, project, "merged")
    other = _branch(db_session, project, "other")
    main_row = _insert_value(db_session, project, entity, owner=None, name="team", value="A")
    member_row = _insert_value(
        db_session, project, entity, owner=merged.id, name="height", value="2m"
    )
    other_row = _insert_value(
        db_session, project, entity, owner=other.id, name="weight", value="90kg"
    )
    return {
        "entity": entity,
        "merged": merged,
        "other": other,
        "main_row": main_row,
        "member_row": member_row,
        "other_row": other_row,
    }


def _main_visible_ids(session: Session) -> set[uuid.UUID]:
    with selected_branch_scope(None):
        return set(session.exec(select(OntologyPropertyValue.id)).all())


def test_membership_widens_main_reads_and_nothing_else(
    db_session: Session, project: Project, world
) -> None:
    assert _main_visible_ids(db_session) == {world["main_row"]}

    _join_main(db_session, project, world["merged"])

    assert _main_visible_ids(db_session) == {world["main_row"], world["member_row"]}
    with selected_branch_scope(None):
        predicate, params = visible_property_sql("v")
        raw = set(
            db_session.exec(
                text(f"SELECT v.id FROM ontology_property_values v WHERE {predicate}").bindparams(
                    **params
                )
            ).scalars()
        )
    assert raw == {world["main_row"], world["member_row"]}


def test_later_branch_sees_member_rows_and_its_overlay_shadows_them(
    db_session: Session, project: Project, world
) -> None:
    _join_main(db_session, project, world["merged"])
    later = _branch(db_session, project, "later")
    overlay = _insert_value(
        db_session, project, world["entity"], owner=later.id, name="height", value="2.1m"
    )

    with selected_branch_scope(later.id):
        visible = set(
            db_session.exec(
                select(OntologyPropertyValue.id)
                .where(visible_property_clause(tenant_id=project.tenant_id))
                .execution_options(include_all_project_branches=True)
            ).all()
        )
    assert visible == {world["main_row"], overlay}
    assert world["other_row"] not in visible


def test_main_may_edit_member_rows_but_not_other_branches(
    db_session: Session, project: Project, world
) -> None:
    _join_main(db_session, project, world["merged"])
    db_session.expire_all()
    with selected_branch_scope(None):
        member = db_session.get(OntologyPropertyValue, world["member_row"])
        assert member is not None and is_main_owned(member)
        member.value_text = "2.05m"
        db_session.flush()

        other = db_session.exec(
            select(OntologyPropertyValue)
            .where(col(OntologyPropertyValue.id) == world["other_row"])
            .execution_options(include_all_project_branches=True)
        ).one()
        assert not is_main_owned(other)
        other.value_text = "91kg"
        with pytest.raises(BranchScopeViolation):
            db_session.flush()
    db_session.rollback()


def test_main_bulk_update_reaches_member_rows_only(
    db_session: Session, project: Project, world
) -> None:
    _join_main(db_session, project, world["merged"])
    with selected_branch_scope(None):
        db_session.exec(
            update(OntologyPropertyValue)
            .where(col(OntologyPropertyValue.entity_id) == world["entity"].id)
            .values(value_text="bulk")
        )
    values = dict(
        db_session.exec(
            text(
                "SELECT id, value_text FROM ontology_property_values WHERE entity_id = :entity"
            ).bindparams(entity=world["entity"].id)
        ).all()
    )
    assert values[world["main_row"]] == "bulk"
    assert values[world["member_row"]] == "bulk"
    assert values[world["other_row"]] == "90kg"


def test_main_upsert_updates_the_member_row_instead_of_duplicating_it(
    db_session: Session, project: Project, world
) -> None:
    with schema_owner(db_session):
        install_adoption_triggers(db_session)
    _join_main(db_session, project, world["merged"])
    db_session.exec(
        text(
            """
            INSERT INTO ontology_property_values
                (id, created_at, updated_at, tenant_id, project_id, project_branch_id,
                 target_kind, entity_id, property_name, value_type, raw_text,
                 value_text, parse_status)
            VALUES (gen_random_uuid(), now(), now(), :tenant, :project, NULL, 'entity',
                    :entity, 'height', 'string', '2.2m', '2.2m', 'parsed')
            ON CONFLICT (entity_id, property_name, project_branch_id)
                WHERE entity_id IS NOT NULL
            DO UPDATE SET value_text = EXCLUDED.value_text
            """
        ).bindparams(tenant=project.tenant_id, project=project.id, entity=world["entity"].id)
    )
    rows = db_session.exec(
        text(
            "SELECT id, project_branch_id, value_text FROM ontology_property_values "
            "WHERE entity_id = :entity AND property_name = 'height'"
        ).bindparams(entity=world["entity"].id)
    ).all()
    # One row: the member's, updated in place and still counted as Main.
    assert [(row.id, row.project_branch_id, row.value_text) for row in rows] == [
        (world["member_row"], world["merged"].id, "2.2m")
    ]


def test_branch_inserts_do_not_adopt_member_rows(
    db_session: Session, project: Project, world
) -> None:
    with schema_owner(db_session):
        install_adoption_triggers(db_session)
    _join_main(db_session, project, world["merged"])
    later = _branch(db_session, project, "later")
    _insert_value(db_session, project, world["entity"], owner=later.id, name="height", value="2.3m")
    owners = set(
        db_session.exec(
            text(
                "SELECT project_branch_id FROM ontology_property_values "
                "WHERE entity_id = :entity AND property_name = 'height'"
            ).bindparams(entity=world["entity"].id)
        ).scalars()
    )
    assert owners == {world["merged"].id, later.id}


def test_member_cache_sees_the_flip_in_its_own_transaction(
    db_session: Session, project: Project, world
) -> None:
    assert main_member_ids(db_session) == frozenset()
    _join_main(db_session, project, world["merged"])
    # The flip inserts the member and then checks rows in the same transaction.
    assert main_member_ids(db_session) == frozenset({world["merged"].id})


def test_a_branch_that_joined_main_cannot_be_purged(
    db_session: Session, project: Project, world
) -> None:
    from backend.modules.project_branches.purge import purge_branch_state

    _join_main(db_session, project, world["merged"])
    with pytest.raises(ValueError, match="joined Main"):
        purge_branch_state(db_session, branch_id=world["merged"].id)


def test_a_branch_that_joined_main_takes_no_more_writes(
    db_session: Session, project: Project, world
) -> None:
    _join_main(db_session, project, world["merged"])
    with selected_branch_scope(world["merged"].id):
        with pytest.raises(BranchScopeViolation, match="read-only"):
            db_session.exec(
                update(OntologyPropertyValue)
                .where(col(OntologyPropertyValue.entity_id) == world["entity"].id)
                .values(value_text="stale worker")
            )
        db_session.add(
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="player",
                canonical_name="Late write",
            )
        )
        with pytest.raises(BranchScopeViolation, match="read-only"):
            db_session.flush()
    db_session.rollback()


def test_the_merged_branchs_own_run_records_still_update(
    db_session: Session, project: Project, world
) -> None:
    _join_main(db_session, project, world["merged"])
    run = db_session.exec(
        select(ProjectBranchMergeRun).where(
            col(ProjectBranchMergeRun.branch_id) == world["merged"].id
        )
    ).one()
    with selected_branch_scope(world["merged"].id):
        run.stage = "cleanup"
        db_session.flush()
    assert run.stage == "cleanup"


def test_a_member_row_without_a_session_is_still_main(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A detached, transient or uninstrumented member row reads as Main.

    The time-series reader filters rows built outside the ORM; asking their
    session raised, and a missing session hid every merged Main row.
    """

    member = _branch(db_session, project, "merged")
    _join_main(db_session, project, member)
    outsider = _branch(db_session, project, "open")
    db_session.commit()
    monkeypatch.setattr(
        "backend.core.db.session._session_factory", lambda: Session(db_session.get_bind())
    )
    monkeypatch.setattr("backend.core.ontology.branch_visibility._process_members", None)

    transient = OntologyPropertyValue(project_branch_id=member.id)
    assert is_main_owned(transient)
    assert not is_main_owned(OntologyPropertyValue(project_branch_id=outsider.id))

    bare = object.__new__(OntologyPropertyValue)
    bare.__dict__["project_branch_id"] = member.id
    assert is_main_owned(bare)
