from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlmodel import Session, select

from backend.core.agent.context import build_tool_registry
from backend.core.agent.publication.control_tool import PublicationControlTool
from backend.core.agent.publication.tool import QueryPublicationsTool
from backend.core.agent.registry import ConversationContext
from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.publishing import PublishedDataset
from backend.models.transforms import Transform
from backend.tests.support.guest_access import define_dimension, restrict_operation

pytestmark = pytest.mark.integration


def _run(tool, payload: dict):
    return asyncio.run(tool.execute(payload))


def _run_as(user: User, project: Project, tool, payload: dict):
    """Run ``tool`` as production dispatch does: in the project's tenant, as the person."""
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(user.id))),
    ):
        return _run(tool, payload)


def _auth_user(user: User) -> AuthUser:
    return AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.display_name or user.email,
        is_admin=user.is_admin,
        tenant_id=user.tenant_id,
    )


def _publication(
    session: Session,
    project: Project,
    user: User,
    *,
    label: str,
    source_type: str,
    source_name: str,
    source_id: uuid.UUID | None = None,
    description: str | None = None,
    visibility: str = "org",
    payload: dict | None = None,
) -> PublishedDataset:
    row = PublishedDataset(
        project_id=project.id,
        source_type=source_type,
        source_id=source_id or uuid.uuid4(),
        source_name_at_publish=source_name,
        published_by=user.id,
        visibility=visibility,
        label=label,
        description=description,
        schema_version=1,
        payload=payload or {},
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def test_search_finds_exact_publication_labels(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    report = _publication(
        db_session,
        project,
        admin_user,
        label="Client Readout QA Addendum Snapshot 2026-05-30",
        source_type="document_workspace",
        source_name="GLP-1 Evidence Atlas Enterprise Research Report v1",
        description="Client readout addendum with caveats and decisions.",
        payload={
            "name": "GLP-1 Evidence Atlas Enterprise Research Report v1",
            "content_format": "docx",
            "materialized_text": (
                "Executive addendum. Decision: separate dashboard signals from caveats."
            ),
        },
    )
    _publication(
        db_session,
        project,
        admin_user,
        label="Clinical Data Transform Snapshot 2026-05-30",
        source_type="transform",
        source_name="GLP-1 Clinical Data Transform v1",
        description="Frozen transform snapshot.",
        payload={
            "display_name": "GLP-1 Clinical Data Transform v1",
            "kind": "sql",
            "source_code": "select * from clinical_trials",
        },
    )

    tool = QueryPublicationsTool(session_factory, project.id, user_id=admin_user.id)
    result = _run(tool, {"action": "search", "query": "Client Readout QA Addendum Snapshot"})

    assert result["row_count"] == 1
    assert result["rows"][0]["id"] == str(report.id)
    assert result["rows"][0]["source_type"] == "document_workspace"
    assert result["source_refs"] == result["rows"][0]["source_refs"]
    assert "Client Readout QA Addendum Snapshot" in result["_llm_summary"]


def test_read_document_workspace_publication_returns_frozen_text(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    publication = _publication(
        db_session,
        project,
        admin_user,
        label="Client Readout QA Addendum Snapshot 2026-05-30",
        source_type="document_workspace",
        source_name="GLP-1 Evidence Atlas Enterprise Research Report v1",
        payload={
            "name": "GLP-1 Evidence Atlas Enterprise Research Report v1",
            "content_format": "docx",
            "source_document_id": "upstream-doc",
            "materialized_text": "Final frozen report text with readout caveats.",
        },
    )

    tool = QueryPublicationsTool(session_factory, project.id, user_id=admin_user.id)
    result = _run(tool, {"action": "read", "publication_id": str(publication.id)})

    assert result["row_count"] == 1
    assert result["publication"]["summary"]["label"] == publication.label
    assert (
        result["publication"]["document_workspace"]["materialized_text_excerpt"]
        == "Final frozen report text with readout caveats."
    )
    assert result["source_refs"][0]["kind"] == "published_dataset"
    assert "Text excerpt" in result["_llm_summary"]


def test_search_exact_label_is_not_hidden_by_wrong_source_type_hint(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    _publication(
        db_session,
        project,
        admin_user,
        label="Client Readout QA Addendum Snapshot 2026-05-30",
        source_type="document_workspace",
        source_name="GLP-1 Evidence Atlas Enterprise Research Report v1",
        payload={
            "materialized_text": (
                "The executive dashboard compact chart-first snapshot is referenced here."
            )
        },
    )
    transform = _publication(
        db_session,
        project,
        admin_user,
        label="Clinical Data Transform Snapshot 2026-05-30",
        source_type="transform",
        source_name="GLP-1 Clinical Data Transform v1",
    )

    tool = QueryPublicationsTool(session_factory, project.id, user_id=admin_user.id)
    result = _run(
        tool,
        {
            "action": "search",
            "query": "Clinical Data Transform Snapshot 2026-05-30",
            "source_type": "document_workspace",
        },
    )

    assert result["rows"][0]["id"] == str(transform.id)
    assert result["rows"][0]["source_type"] == "transform"
    assert result["row_count"] == 1


def test_search_flags_duplicate_publication_groups(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    source_id = uuid.uuid4()
    _publication(
        db_session,
        project,
        admin_user,
        label="Duplicate source closure",
        source_type="transform",
        source_id=source_id,
        source_name="GLP-1 Clinical Data Transform v1",
    )
    latest = _publication(
        db_session,
        project,
        admin_user,
        label="Duplicate source closure",
        source_type="transform",
        source_id=source_id,
        source_name="GLP-1 Clinical Data Transform v1",
    )

    tool = QueryPublicationsTool(session_factory, project.id, user_id=admin_user.id)
    result = _run(tool, {"action": "search", "query": "Duplicate source closure"})

    assert result["row_count"] == 2
    assert result["duplicate_groups"] == [
        {
            "label": "Duplicate source closure",
            "source_type": "transform",
            "source_id": str(source_id),
            "count": 2,
            "latest_publication_id": str(latest.id),
            "publication_ids": [str(latest.id), str(result["rows"][1]["id"])],
        }
    ]
    assert "Duplicate publication groups detected" in result["_llm_summary"]


def test_personal_publications_are_visible_only_to_publisher(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
    normal_user: User,
) -> None:
    personal = _publication(
        db_session,
        project,
        admin_user,
        label="Private publication",
        source_type="document_workspace",
        source_name="Private report",
        visibility="personal",
    )

    owner_tool = QueryPublicationsTool(session_factory, project.id, user_id=admin_user.id)
    other_tool = QueryPublicationsTool(session_factory, project.id, user_id=normal_user.id)

    assert _run(owner_tool, {"action": "list"})["row_count"] == 1
    assert _run(other_tool, {"action": "list"})["row_count"] == 0
    assert _run(other_tool, {"action": "read", "publication_id": str(personal.id)}) == {
        "error": "Publication not found"
    }


def test_control_publication_reuses_recent_identical_publish(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    existing = _publication(
        db_session,
        project,
        admin_user,
        label="Transform source closure",
        source_type="transform",
        source_name="GLP-1 Evidence Transform v1",
        description="Closure snapshot",
        visibility="personal",
        payload={"source_code": "select 1"},
    )

    tool = PublicationControlTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
        auth_user=_auth_user(admin_user),
    )
    result = _run(
        tool,
        {
            "action": "publish",
            "source_type": "transform",
            "source_id": str(existing.source_id),
            "visibility": "personal",
            "label": "Transform source closure",
            "description": "Closure snapshot",
        },
    )

    assert result["idempotent_reuse"] is True
    assert result["publication"]["id"] == str(existing.id)
    rows = db_session.exec(
        select(PublishedDataset).where(PublishedDataset.label == "Transform source closure")
    ).all()
    assert len(rows) == 1


def test_registry_exposes_publication_query_tool(
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    registry, _ = build_tool_registry(
        project.id,
        admin_user.id,
        uuid.uuid4(),
        embedder=None,
        vectors=None,
        session_factory=session_factory,
    )

    tool_names = {tool.name() for tool in registry.manifest(ConversationContext())}
    assert "query_publications" in tool_names


def test_registry_exposes_publication_control(
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    registry, _ = build_tool_registry(
        project.id,
        admin_user.id,
        uuid.uuid4(),
        embedder=None,
        vectors=None,
        session_factory=session_factory,
        auth_user=_auth_user(admin_user),
    )

    names = {tool.name() for tool in registry.manifest(ConversationContext())}

    assert "control_publication" in names


def test_publication_control_publishes_transform_snapshot(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    transform = Transform(
        project_id=project.id,
        display_name="Publishable Transform",
        kind="sql",
        source_code="SELECT 1 AS value",
        inputs=[],
        version=7,
    )
    db_session.add(transform)
    db_session.commit()
    db_session.refresh(transform)

    tool = PublicationControlTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
        auth_user=_auth_user(admin_user),
    )

    result = _run_as(
        admin_user,
        project,
        tool,
        {
            "action": "publish",
            "source_type": "transform",
            "source_id": str(transform.id),
            "label": "Publishable Transform Snapshot 2026-05-30",
            "description": "Regression publication control snapshot.",
            "visibility": "personal",
        },
    )

    assert "error" not in result
    publication = result["publication"]
    assert publication["label"] == "Publishable Transform Snapshot 2026-05-30"
    assert publication["source_type"] == "transform"
    assert publication["source_id"] == str(transform.id)
    assert publication["payload_version"] == 7
    assert publication["payload_output"] == {
        "asset_kind": None,
        "asset_id": None,
    }

    row = db_session.get(PublishedDataset, uuid.UUID(publication["id"]))
    assert row is not None
    assert row.payload["source_code"] == "SELECT 1 AS value"


def test_publication_control_requires_export_of_the_source(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    transform = Transform(
        project_id=project.id,
        display_name="Export-restricted transform",
        kind="sql",
        source_code="SELECT 'restricted formula' AS value",
        inputs=[],
        version=1,
    )
    db_session.add(transform)
    db_session.commit()
    db_session.refresh(transform)
    defined = define_dimension(db_session, project, "release", ["outside"])
    restrict_operation(db_session, defined, "transform", transform.id, "export", "outside")
    db_session.commit()

    tool = PublicationControlTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
        auth_user=_auth_user(admin_user),
    )
    result = _run_as(
        admin_user,
        project,
        tool,
        {
            "action": "publish",
            "source_type": "transform",
            "source_id": str(transform.id),
            "label": "Restricted transform snapshot",
            "visibility": "personal",
        },
    )

    assert result == {"error": "This content cannot be exported"}
    rows = db_session.exec(
        select(PublishedDataset).where(PublishedDataset.source_id == transform.id)
    ).all()
    assert rows == []


def test_publication_control_requires_publication_create(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
) -> None:
    """An agent publishes with its person's authority: a viewer cannot publish."""
    from backend.tests.support.asset_sharing_api import member

    member(db_session, project, normal_user, role="viewer")
    transform = Transform(
        project_id=project.id,
        display_name="Open transform",
        kind="sql",
        source_code="SELECT 1 AS value",
        inputs=[],
        version=1,
    )
    db_session.add(transform)
    db_session.commit()
    db_session.refresh(transform)

    tool = PublicationControlTool(
        session_factory,
        project.id,
        user_id=normal_user.id,
        auth_user=_auth_user(normal_user),
    )
    result = _run_as(
        normal_user,
        project,
        tool,
        {
            "action": "publish",
            "source_type": "transform",
            "source_id": str(transform.id),
            "label": "Viewer snapshot",
            "visibility": "personal",
        },
    )

    assert "error" in result, result
    assert (
        db_session.exec(
            select(PublishedDataset).where(PublishedDataset.source_id == transform.id)
        ).first()
        is None
    )
