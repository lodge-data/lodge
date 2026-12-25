"""Read paths for :class:`QueryTransformWorkspaceTool`.

Drafts and publications are both visible, tagged ``kind``, and
publication reads are served from the frozen snapshot rather than the
live transform. Per-user visibility of personal publications is the
trust boundary here.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlmodel import Session

from backend.core.agent.transform import QueryTransformWorkspaceTool
from backend.core.auth.base import AuthUser
from backend.core.publishing.service import publish
from backend.models.access.users import User
from backend.models.assets.edges import EmitterEnvelope
from backend.models.assets.provenance_operations import ORIGIN_DETERMINISTIC_SYSTEM
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.models.transforms import Transform, TransformKind
from backend.modules.assets import AssetKind
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.modules.provenance.mutation_gateway import create_provenance_operation

pytestmark = pytest.mark.integration


def _seed_transform(
    session: Session,
    project: Project,
    *,
    display_name: str = "Aggregate sales",
    source_code: str = "SELECT 1",
    user_id: uuid.UUID | None = None,
) -> Transform:
    t = Transform(
        id=uuid.uuid4(),
        project_id=project.id,
        display_name=display_name,
        kind=TransformKind.SQL.value,
        source_code=source_code,
        inputs=[],
        created_by=user_id,
    )
    session.add(t)
    session.commit()
    session.refresh(t)
    return t


def _run(tool: QueryTransformWorkspaceTool, payload: dict):
    return asyncio.run(tool.execute(payload))


def _auth_user(user: User) -> AuthUser:
    return AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.display_name,
        is_admin=user.is_admin,
        tenant_id=user.tenant_id,
    )


class TestList:
    def test_list_returns_drafts_and_publications(
        self,
        db_session: Session,
        session_factory,
        project: Project,
        admin_user: User,
    ) -> None:
        transform = _seed_transform(db_session, project, user_id=admin_user.id)
        publish(
            db_session,
            project_id=project.id,
            source_type="transform",
            source_id=transform.id,
            user_id=admin_user.id,
            visibility="org",
            label="v1",
        )
        db_session.commit()

        tool = QueryTransformWorkspaceTool(
            session_factory,
            project.id,
            user_id=admin_user.id,
            user=_auth_user(admin_user),
        )
        result = _run(tool, {"action": "list"})
        kinds = {row["kind"] for row in result["transforms"]}
        assert kinds == {"live", "publication"}


class TestPublicationActions:
    def test_get_for_publication_reads_payload(
        self,
        db_session: Session,
        session_factory,
        project: Project,
        admin_user: User,
    ) -> None:
        transform = _seed_transform(
            db_session,
            project,
            display_name="Sales rollup",
            source_code="SELECT 1",
            user_id=admin_user.id,
        )
        pub = publish(
            db_session,
            project_id=project.id,
            source_type="transform",
            source_id=transform.id,
            user_id=admin_user.id,
            visibility="org",
            label="v1",
        )
        db_session.commit()

        tool = QueryTransformWorkspaceTool(
            session_factory,
            project.id,
            user_id=admin_user.id,
            user=_auth_user(admin_user),
        )
        result = _run(
            tool,
            {
                "action": "get",
                "kind": "publication",
                "transform_id": str(pub.id),
            },
        )
        assert result["transform"]["kind"] == "publication"
        assert result["transform"]["display_name"] == "Sales rollup"

    def test_read_source_for_publication_returns_frozen_source(
        self,
        db_session: Session,
        session_factory,
        project: Project,
        admin_user: User,
    ) -> None:
        transform = _seed_transform(
            db_session,
            project,
            source_code="SELECT 42 AS answer",
            user_id=admin_user.id,
        )
        pub = publish(
            db_session,
            project_id=project.id,
            source_type="transform",
            source_id=transform.id,
            user_id=admin_user.id,
            visibility="org",
            label="v1",
        )
        # Mutating the live transform after publish must NOT affect
        # what the publication reports -- otherwise the citation isn't
        # actually frozen.
        create_provenance_operation(
            db_session,
            target_kind=AssetKind.TRANSFORM,
            target_id=transform.id,
            project_id=project.id,
            tenant_id=project.tenant_id,
            operation_type="test_source_edit",
            origin_class=ORIGIN_DETERMINISTIC_SYSTEM,
            emitter=EmitterEnvelope(tool_name="test_publication_snapshot"),
        )
        transform.source_code = "SELECT 99 AS drift"
        db_session.add(transform)
        db_session.commit()

        tool = QueryTransformWorkspaceTool(
            session_factory,
            project.id,
            user_id=admin_user.id,
            user=_auth_user(admin_user),
        )
        result = _run(
            tool,
            {
                "action": "read_source",
                "kind": "publication",
                "transform_id": str(pub.id),
            },
        )
        assert result["source_code"] == "SELECT 42 AS answer"

    def test_list_versions_on_publication_is_rejected(
        self,
        db_session: Session,
        session_factory,
        project: Project,
        admin_user: User,
    ) -> None:
        transform = _seed_transform(db_session, project, user_id=admin_user.id)
        pub = publish(
            db_session,
            project_id=project.id,
            source_type="transform",
            source_id=transform.id,
            user_id=admin_user.id,
            visibility="org",
            label="v1",
        )
        db_session.commit()

        tool = QueryTransformWorkspaceTool(
            session_factory,
            project.id,
            user_id=admin_user.id,
            user=_auth_user(admin_user),
        )
        result = _run(
            tool,
            {
                "action": "list_versions",
                "kind": "publication",
                "transform_id": str(pub.id),
            },
        )
        assert "publications" in result["error"].lower()


class TestPersonalPublicationVisibility:
    def test_personal_publication_invisible_to_other_user(
        self,
        db_session: Session,
        session_factory,
        project: Project,
        admin_user: User,
        normal_user: User,
    ) -> None:
        transform = _seed_transform(db_session, project, user_id=admin_user.id)
        publish(
            db_session,
            project_id=project.id,
            source_type="transform",
            source_id=transform.id,
            user_id=admin_user.id,
            visibility="personal",
            label="Admin private",
        )
        db_session.commit()

        db_session.add(
            ProjectMember(
                project_id=project.id,
                user_id=normal_user.id,
                role_id=role_id_for_key(
                    db_session, key="viewer", tenant_id=project.tenant_id
                ),
            )
        )
        db_session.commit()

        # ``list`` also returns the live draft, so compare publications
        # only -- the draft's visibility is a separate concern.
        def _publications(result: dict) -> list[dict]:
            return [row for row in result["transforms"] if row["kind"] == "publication"]

        # The non-publishing user must not see the personal publication.
        other_tool = QueryTransformWorkspaceTool(
            session_factory,
            project.id,
            user_id=normal_user.id,
            user=_auth_user(normal_user),
        )
        assert _publications(_run(other_tool, {"action": "list"})) == []

        # The publisher does see it.
        owner_tool = QueryTransformWorkspaceTool(
            session_factory,
            project.id,
            user_id=admin_user.id,
            user=_auth_user(admin_user),
        )
        owner_publications = _publications(_run(owner_tool, {"action": "list"}))
        assert len(owner_publications) == 1
        assert owner_publications[0]["label"] == "Admin private"
