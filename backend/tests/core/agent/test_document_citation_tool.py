"""The verify_document_quote agent tool: registration and behaviour."""

from __future__ import annotations

import asyncio
import uuid

import pytest

from backend.core.agent.context import build_tool_registry
from backend.core.agent.document_citation_tool import VerifyDocumentQuoteTool
from backend.core.agent.registry import ConversationContext
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.tests.core.agent.workspace_build_tool_test_helpers import auth_user
from backend.tests.support.document_citation_fixtures import make_paged_document

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("acting_admin")]


def _tool(session_factory, project: Project, user: User) -> VerifyDocumentQuoteTool:
    return VerifyDocumentQuoteTool(session_factory, project.id, user_id=user.id)


def test_registered_read_only_with_a_description_when_documents_exist(
    session_factory, db_session, project: Project, admin_user: User
) -> None:
    def _names() -> dict:
        registry, _ = build_tool_registry(
            project.id,
            admin_user.id,
            uuid.uuid4(),
            embedder=None,
            vectors=None,
            session_factory=session_factory,
            auth_user=auth_user(admin_user),
        )
        return {tool.name(): tool for tool in registry.manifest(ConversationContext())}

    assert "verify_document_quote" not in _names()
    make_paged_document(db_session, project)

    tool = _names()["verify_document_quote"]

    assert tool.is_read_only() is True
    assert tool.requires_source_refs() is True
    schema = tool.schema()
    assert "Check a citation before you report it" in schema["description"]
    assert schema["parameters"]["required"] == ["document_id", "quote"]


def test_verified_quote_cites_the_page(
    session_factory, db_session, project: Project, admin_user: User
) -> None:
    paged = make_paged_document(db_session, project)

    result = asyncio.run(
        _tool(session_factory, project, admin_user).execute(
            {"document_id": str(paged.id), "quote": "works at Acme Corp", "page_number": 2}
        )
    )

    assert result["status"] == "verified"
    assert result["source_refs"] == [
        {
            "kind": "document",
            "id": str(paged.id),
            "locator": {"page_number": 2},
            "label": "Board minutes p. 2",
            "edge_type": "quotes_from",
        }
    ]


def test_mismatch_points_at_the_right_page(
    session_factory, db_session, project: Project, admin_user: User
) -> None:
    paged = make_paged_document(db_session, project)

    result = asyncio.run(
        _tool(session_factory, project, admin_user).execute(
            {"document_id": str(paged.id), "quote": "Beacon LLC hired", "page_number": 1}
        )
    )

    assert result["status"] == "mismatch"
    assert result["found_on_pages"] == [3]
    assert result["source_refs"][0]["locator"] is None


@pytest.mark.parametrize(
    "extra",
    [
        {"page_number": 1, "chunk_index": 0},
        {},
        {"page_number": "one"},
    ],
)
def test_malformed_calls_return_an_error(
    session_factory, db_session, project: Project, admin_user: User, extra: dict
) -> None:
    paged = make_paged_document(db_session, project)

    result = asyncio.run(
        _tool(session_factory, project, admin_user).execute(
            {"document_id": str(paged.id), "quote": "Acme Corp", **extra}
        )
    )

    assert "error" in result


def test_document_outside_the_project_is_not_found(
    session_factory, db_session, project: Project, admin_user: User
) -> None:
    other = Project(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        name="Other",
        description="",
        owner_id=admin_user.id,
    )
    db_session.add(other)
    db_session.commit()
    foreign = make_paged_document(db_session, other)

    result = asyncio.run(
        _tool(session_factory, project, admin_user).execute(
            {"document_id": str(foreign.id), "quote": "Acme Corp", "page_number": 1}
        )
    )

    assert result == {"error": "Document not found"}


def test_caller_without_content_access_is_refused(
    session_factory, db_session, project: Project, normal_user: User
) -> None:
    paged = make_paged_document(db_session, project)

    result = asyncio.run(
        _tool(session_factory, project, normal_user).execute(
            {"document_id": str(paged.id), "quote": "Acme Corp", "page_number": 1}
        )
    )

    assert result == {"error": "You cannot read document content in this project"}


def test_deleted_or_consent_revoked_document_is_not_found(
    session_factory, db_session, project: Project, admin_user: User
) -> None:
    from datetime import UTC, datetime

    from backend.modules.compliance.consent import record_consent, revoke_consent

    deleted = make_paged_document(db_session, project)
    deleted.document.deleted_at = datetime.now(UTC)
    db_session.add(deleted.document)
    revoked = make_paged_document(db_session, project)
    consent = record_consent(db_session, revoked.id, basis="subject consent")
    revoke_consent(db_session, revoked.id, consent.id, reason="withdrawn")
    db_session.commit()

    for paged in (deleted, revoked):
        result = asyncio.run(
            _tool(session_factory, project, admin_user).execute(
                {"document_id": str(paged.id), "quote": "Acme Corp", "page_number": 1}
            )
        )
        assert result == {"error": "Document not found"}
