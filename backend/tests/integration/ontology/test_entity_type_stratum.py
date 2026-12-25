"""Stratum + parent_type (type-DAG) governance on entity type definitions."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    STRATUM_WORLD,
    EntityTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology import (
    InvalidParentTypeError,
    InvalidStratumError,
    create_type_definition,
    deprecate_type_definition,
    update_type_definition,
)

pytestmark = pytest.mark.integration


def _create(session: Session, project: Project, name: str, **kw) -> EntityTypeDefinition:
    return create_type_definition(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        display_name=name.title(),
        **kw,
    )


class TestCreateStratum:
    def test_default_stratum_is_world(self, db_session: Session, project: Project) -> None:
        row = _create(db_session, project, "person")
        assert row.stratum == STRATUM_WORLD
        assert row.parent_type is None

    def test_explicit_stratum_and_parent(self, db_session: Session, project: Project) -> None:
        _create(db_session, project, "organization")
        db_session.commit()
        child = _create(
            db_session,
            project,
            "parish",
            stratum=STRATUM_WORLD,
            parent_type="organization",
        )
        assert child.stratum == STRATUM_WORLD
        assert child.parent_type == "organization"

    def test_rejects_invalid_stratum(self, db_session: Session, project: Project) -> None:
        with pytest.raises(InvalidStratumError):
            _create(db_session, project, "person", stratum="galaxy")

    def test_rejects_nonexistent_parent(self, db_session: Session, project: Project) -> None:
        with pytest.raises(InvalidParentTypeError):
            _create(db_session, project, "parish", parent_type="organization")

    def test_rejects_deprecated_parent(self, db_session: Session, project: Project) -> None:
        parent = _create(db_session, project, "organization")
        db_session.commit()
        deprecate_type_definition(db_session, parent.id)
        db_session.commit()
        with pytest.raises(InvalidParentTypeError):
            _create(db_session, project, "parish", parent_type="organization")

    def test_rejects_cross_stratum_parent(self, db_session: Session, project: Project) -> None:
        _create(db_session, project, "organization", stratum=STRATUM_WORLD)
        db_session.commit()
        with pytest.raises(InvalidParentTypeError):
            _create(
                db_session,
                project,
                "campaign",
                stratum=STRATUM_OPERATIONAL,
                parent_type="organization",
            )

    def test_rejects_self_parent(self, db_session: Session, project: Project) -> None:
        with pytest.raises(InvalidParentTypeError):
            _create(db_session, project, "organization", parent_type="organization")


class TestUpdateStratum:
    def test_update_sets_stratum_and_parent(
        self, db_session: Session, project: Project
    ) -> None:
        _create(db_session, project, "place")
        row = _create(db_session, project, "city")
        db_session.commit()
        updated = update_type_definition(
            db_session,
            type_id=row.id,
            parent_type="place",
        )
        assert updated is not None
        assert updated.parent_type == "place"
        assert updated.stratum == STRATUM_WORLD

    def test_update_rejects_invalid_stratum(
        self, db_session: Session, project: Project
    ) -> None:
        row = _create(db_session, project, "person")
        db_session.commit()
        with pytest.raises(InvalidStratumError):
            update_type_definition(db_session, type_id=row.id, stratum="nebula")

    def test_update_stratum_change_rejects_now_cross_stratum_parent(
        self, db_session: Session, project: Project
    ) -> None:
        # world parent + world child is fine; flipping the child to
        # 'operational' must reject because the parent is still 'world'.
        _create(db_session, project, "organization", stratum=STRATUM_WORLD)
        child = _create(
            db_session,
            project,
            "parish",
            stratum=STRATUM_WORLD,
            parent_type="organization",
        )
        db_session.commit()
        with pytest.raises(InvalidParentTypeError):
            update_type_definition(db_session, type_id=child.id, stratum=STRATUM_OPERATIONAL)

    def test_update_can_clear_parent_while_changing_stratum(
        self, db_session: Session, project: Project
    ) -> None:
        _create(db_session, project, "organization", stratum=STRATUM_WORLD)
        child = _create(
            db_session,
            project,
            "parish",
            stratum=STRATUM_WORLD,
            parent_type="organization",
        )
        db_session.commit()
        updated = update_type_definition(
            db_session,
            type_id=child.id,
            stratum=STRATUM_OPERATIONAL,
            clear_fields={"parent_type"},
        )
        assert updated is not None
        assert updated.stratum == STRATUM_OPERATIONAL
        assert updated.parent_type is None

    def test_update_rejects_cycle(self, db_session: Session, project: Project) -> None:
        # a -> b (b is a's parent), then try to make a be b's parent.
        a = _create(db_session, project, "org_a")
        b = _create(db_session, project, "org_b", parent_type="org_a")
        db_session.commit()
        assert b.parent_type == "org_a"
        with pytest.raises(InvalidParentTypeError):
            update_type_definition(db_session, type_id=a.id, parent_type="org_b")


class TestDbConstraint:
    def test_check_constraint_rejects_bad_stratum(
        self, db_session: Session, project: Project
    ) -> None:
        # The ck_entity_type_def_stratum CHECK is built from the model's
        # __table_args__, so a raw insert that bypasses the service still
        # fails at the DB.
        with pytest.raises(IntegrityError):
            with db_session.begin_nested():
                db_session.execute(
                    text(
                        "INSERT INTO entity_type_definitions "
                        "(id, tenant_id, project_id, name, display_name, stratum) "
                        "VALUES (:id, :tenant_id, :project_id, :name, :display, :stratum)"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "tenant_id": project.tenant_id,
                        "project_id": project.id,
                        "name": "bad_stratum_type",
                        "display": "Bad",
                        "stratum": "galaxy",
                    },
                )
                db_session.flush()
