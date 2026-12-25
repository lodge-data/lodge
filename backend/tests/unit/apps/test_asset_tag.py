"""Tests for the AssetTag model."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.assets.tags import AssetTag
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("acting_admin")]


def _document(session: Session, project: Project) -> uuid.UUID:
    document = Document(
        project_id=project.id,
        title="Tagged",
        source_path=f"/tmp/{uuid.uuid4()}.txt",
        mime_type="text/plain",
    )
    session.add(document)
    session.flush()
    return document.id


def _entity(session: Session, project: Project) -> uuid.UUID:
    entity = Entity(project_id=project.id, entity_type="record", canonical_name="Tagged")
    session.add(entity)
    session.flush()
    return entity.id


class TestAssetTagBasics:
    def test_insert_and_readback(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        tag = AssetTag(
            project_id=project.id,
            asset_kind="document",
            asset_id=_document(db_session, project),
            label="important",
            color="#ff0000",
            created_by=admin_user.id,
        )
        db_session.add(tag)
        db_session.flush()

        fetched = db_session.scalars(select(AssetTag).where(AssetTag.id == tag.id)).one()
        assert fetched.label == "important"
        assert fetched.color == "#ff0000"
        assert fetched.asset_kind == "document"
        # The database stamps the organization of the person writing.
        assert fetched.tenant_id == project.tenant_id

    def test_tenant_id_column_present(self) -> None:
        assert "tenant_id" in AssetTag.model_fields


class TestUniqueConstraint:
    def test_same_label_twice_on_one_asset_raises(
        self, db_session: Session, project: Project
    ) -> None:
        asset_id = _document(db_session, project)
        db_session.add(
            AssetTag(
                project_id=project.id,
                asset_kind="document",
                asset_id=asset_id,
                label="pii",
            )
        )
        db_session.flush()

        db_session.add(
            AssetTag(
                project_id=project.id,
                asset_kind="document",
                asset_id=asset_id,
                label="pii",
            )
        )
        with pytest.raises(IntegrityError):
            db_session.flush()
        db_session.rollback()

    def test_same_label_on_different_asset_is_ok(
        self, db_session: Session, project: Project
    ) -> None:
        db_session.add_all(
            [
                AssetTag(
                    project_id=project.id,
                    asset_kind="document",
                    asset_id=_document(db_session, project),
                    label="draft",
                ),
                AssetTag(
                    project_id=project.id,
                    asset_kind="document",
                    asset_id=_document(db_session, project),
                    label="draft",
                ),
            ]
        )
        db_session.flush()

        rows = db_session.scalars(select(AssetTag).where(AssetTag.project_id == project.id)).all()
        assert len(rows) == 2

    def test_same_label_across_projects_is_ok(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        other = Project(name=f"p-{uuid.uuid4().hex[:8]}", owner_id=admin_user.id)
        db_session.add(other)
        db_session.flush()

        asset_id = _entity(db_session, project)
        db_session.add_all(
            [
                AssetTag(
                    project_id=project.id,
                    asset_kind="entity",
                    asset_id=asset_id,
                    label="vip",
                ),
                AssetTag(
                    project_id=other.id,
                    asset_kind="entity",
                    asset_id=_entity(db_session, other),
                    label="vip",
                ),
            ]
        )
        db_session.flush()
        rows = db_session.scalars(select(AssetTag).where(AssetTag.label == "vip")).all()
        assert {row.project_id for row in rows} == {project.id, other.id}

    def test_an_asset_is_tagged_only_from_its_own_project(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        other = Project(name=f"p-{uuid.uuid4().hex[:8]}", owner_id=admin_user.id)
        db_session.add(other)
        db_session.flush()
        db_session.add(
            AssetTag(
                project_id=other.id,
                asset_kind="entity",
                asset_id=_entity(db_session, project),
                label="vip",
            )
        )
        with pytest.raises(ProgrammingError, match="row-level security"):
            db_session.flush()
        db_session.rollback()
