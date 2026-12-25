from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlmodel import Session, col, select

from backend.core.agent.transform import TransformControlTool
from backend.core.auth.base import AuthUser
from backend.models.access.users import User
from backend.models.assets.versions import AssetVersion
from backend.models.documents.collab_documents import CollabDocument
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.models.transforms import Transform, TransformKind
from backend.modules.assets import AssetKind
from backend.modules.compliance.export_controls import ExportControls, set_export_controls
from backend.modules.permissions.role_lookup import role_id_for_key

pytestmark = pytest.mark.integration


def _auth_user(user: User) -> AuthUser:
    return AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.email,
        is_admin=user.is_admin,
    )


def _run(tool: TransformControlTool, payload: dict):
    return asyncio.run(tool.execute(payload))


def test_create_transform_can_return_metadata_without_open_command(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    tool = TransformControlTool(
        session_factory,
        project.id,
        admin_user.id,
        _auth_user(admin_user),
    )

    result = _run(
        tool,
        {
            "action": "create",
            "display_name": "Agent SQL",
            "kind": TransformKind.SQL.value,
            "source": "SELECT 1 AS answer",
            "open": False,
        },
    )

    assert result["created"] is True
    assert result["render_hint"] == "transform_command"
    assert "command" not in result

    transform = db_session.get(Transform, uuid.UUID(result["transform"]["id"]))
    assert transform is not None
    assert transform.display_name == "Agent SQL"

    versions = db_session.scalars(
        select(AssetVersion).where(col(AssetVersion.asset_id) == transform.id)
    ).all()
    assert len(versions) == 1


def test_replace_source_resets_collab_document_and_forces_reload(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    transform = Transform(
        id=uuid.uuid4(),
        project_id=project.id,
        display_name="Editable SQL",
        kind=TransformKind.SQL.value,
        source_code="SELECT 1 AS old_value",
        inputs=[],
        created_by=admin_user.id,
    )
    db_session.add(transform)
    db_session.flush()
    collab = CollabDocument(
        project_id=project.id,
        asset_kind=AssetKind.TRANSFORM.value,
        asset_id=transform.id,
        doc_key="source_code",
        hocuspocus_name=f"transform:{transform.id}:source_code",
        ydoc_state=b"stale-yjs-state",
        materialized_text=transform.source_code or "",
    )
    db_session.add(collab)
    db_session.commit()

    tool = TransformControlTool(
        session_factory,
        project.id,
        admin_user.id,
        _auth_user(admin_user),
    )
    result = _run(
        tool,
        {
            "action": "replace_source",
            "transform_id": str(transform.id),
            "source": "SELECT 2 AS new_value",
        },
    )

    assert result["command"]["force_reload"] is True
    assert result["command"]["workspace_id"] == str(transform.id)

    db_session.refresh(transform)
    db_session.refresh(collab)
    assert transform.source_code == "SELECT 2 AS new_value"
    assert transform.version == 2
    assert collab.materialized_text == "SELECT 2 AS new_value"
    assert collab.ydoc_state is None


def test_open_and_read_source_obey_export_controls(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    normal_user: User,
) -> None:
    transform = Transform(
        id=uuid.uuid4(),
        project_id=project.id,
        display_name="Restricted SQL",
        kind=TransformKind.SQL.value,
        source_code="SELECT secret_value FROM restricted_table",
        inputs=[],
        created_by=admin_user.id,
    )
    db_session.add_all(
        [
            transform,
            ProjectMember(
                project_id=project.id,
                user_id=normal_user.id,
                role_id=role_id_for_key(
                    db_session, key="editor", tenant_id=project.tenant_id
                ),
            ),
        ]
    )
    set_export_controls(db_session, project.id, ExportControls(classification="ITAR"))
    db_session.commit()

    tool = TransformControlTool(
        session_factory,
        project.id,
        normal_user.id,
        _auth_user(normal_user),
    )

    for action in ("open", "read_source"):
        result = _run(tool, {"action": action, "transform_id": str(transform.id)})
        assert result == {"error": "Access denied by export controls"}
