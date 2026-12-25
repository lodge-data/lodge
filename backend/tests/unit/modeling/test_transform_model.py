"""Transform model database behavior tests."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.transforms import Transform, TransformOperationKind, TransformRead
from backend.tests.unit.modeling.transform_model_test_helpers import seed_transform

pytestmark = pytest.mark.unit


class TestRowDefaults:
    def test_create_with_minimum_fields_populates_defaults(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        t = seed_transform(db_session, project)
        assert t.version == 1
        assert t.inputs == []
        assert t.output_asset_kind is None
        assert t.output_asset_id is None
        assert t.operation_kind == TransformOperationKind.CODE.value
        assert t.operation_config == {}
        assert t.archived_at is None
        assert t.created_at is not None
        assert t.updated_at is not None

    def test_inputs_jsonb_round_trips(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        upstream_id = uuid.uuid4()
        t = seed_transform(
            db_session,
            project,
            inputs=[{"kind": "datatable", "id": str(upstream_id)}],
        )
        # Re-fetch from a clean session view.
        db_session.expire(t)
        refreshed = db_session.get(Transform, t.id)
        assert refreshed is not None
        assert refreshed.inputs == [{"kind": "datatable", "id": str(upstream_id)}]

    def test_read_schema_serializes(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        t = seed_transform(db_session, project)
        read = TransformRead.model_validate(t)
        assert read.id == t.id
        assert read.project_id == project.id
        assert read.kind == "sql"
        assert read.operation_kind == "code"
        assert read.operation_config == {}
        assert read.version == 1


class TestForeignKeys:
    def test_project_delete_cascades_transforms(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """A transform without its project is meaningless - the
        upstream / downstream asset references all live in
        that project's namespace. Cascade so a project hard
        delete doesn't leave dead transform rows pointing at
        nothing."""
        t = seed_transform(db_session, project)
        t_id = t.id
        # Delete the project at SQL level - the API layer's
        # delete_project does cleanup first, but the FK
        # behavior under the hood must still be CASCADE.
        db_session.execute(
            text("DELETE FROM projects WHERE id = :pid"),
            {"pid": str(project.id)},
        )
        db_session.commit()
        assert db_session.get(Transform, t_id) is None

    def test_user_delete_nulls_created_by(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """An author leaves the institution; the transforms they
        wrote should survive - their work is now collective.
        ``ON DELETE SET NULL`` keeps the row, drops the
        attribution. (The activity_event stream still carries
        per-edit history attributed to the deleted user via
        the audit log, just not on the row itself.)"""
        # A separate user (not the project owner - that one
        # would cascade through Project).
        author = User(
            id=uuid.uuid4(),
            email="author@test.local",
            display_name="author",
            hashed_password="x",
            is_admin=False,
            is_active=True,
        )
        db_session.add(author)
        db_session.commit()

        t = seed_transform(db_session, project, created_by=author.id)
        t_id = t.id
        db_session.execute(
            text("DELETE FROM users WHERE id = :uid"),
            {"uid": str(author.id)},
        )
        db_session.commit()
        refreshed = db_session.get(Transform, t_id)
        assert refreshed is not None
        assert refreshed.created_by is None


class TestKindCheckConstraint:
    def test_db_check_rejects_unknown_kind_via_orm(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """The Pydantic validator catches unknown kinds at the
        API boundary, but raw ORM writes bypass Pydantic. Pin
        the storage-layer CHECK so a fixture / backfill /
        migration script can't land a poison row that the
        executor would silently no-op on dispatch."""
        bad = Transform(
            id=uuid.uuid4(),
            project_id=project.id,
            display_name="rogue",
            kind="ruby",  # not in the CHECK
            source_code="puts 1",
        )
        db_session.add(bad)
        with pytest.raises(IntegrityError, match="ck_transform_kind"):
            db_session.commit()
        db_session.rollback()

    def test_db_check_rejects_unknown_operation_kind_via_orm(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        bad = Transform(
            id=uuid.uuid4(),
            project_id=project.id,
            display_name="bad operation",
            kind="sql",
            operation_kind="bespoke_lookup",
            source_code="SELECT 1",
        )
        db_session.add(bad)
        with pytest.raises(IntegrityError, match="ck_transform_operation_kind"):
            db_session.commit()
        db_session.rollback()


class TestUniqueConstraint:
    def test_duplicate_name_within_project_rejected(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        seed_transform(db_session, project, display_name="dup")
        with pytest.raises(IntegrityError):
            seed_transform(db_session, project, display_name="dup")
        db_session.rollback()

    def test_same_name_in_different_project_allowed(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        other = Project(
            id=uuid.uuid4(),
            name="other",
            description="",
            owner_id=project.owner_id,
        )
        db_session.add(other)
        db_session.commit()
        seed_transform(db_session, project, display_name="reused")
        # Same display_name, different project - must succeed.
        t2 = seed_transform(db_session, other, display_name="reused")
        assert t2.id is not None
