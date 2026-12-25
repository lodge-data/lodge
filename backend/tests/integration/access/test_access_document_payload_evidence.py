"""Whole original files require every independently governed extracted child."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.documents.documents import Document, DocumentChunk, DocumentElement
from backend.modules.permissions.data_access.operation_requirements import (
    admitted_document_payload_evidence,
)
from backend.modules.permissions.data_access.store import (
    intern_requirements,
    replace_principal_grants,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.data_access import access_fixture as access_fixture


@pytest.mark.parametrize("access_fixture", [None, "legacy"], indirect=True)
@pytest.mark.parametrize("child_kind", ["chunk", "element"])
def test_original_payload_requires_hidden_children_and_live_grants(
    engine, owner_engine, access_fixture, child_kind
):
    f = access_fixture
    table = "document_chunks" if child_kind == "chunk" else "document_elements"
    with Session(owner_engine) as session:
        document = Document(
            project_id=f.project, tenant_id=f.tenant, title="Original", source_path="original.txt"
        )
        session.add(document)
        session.flush()
        document_id = document.id
        common = {"document_id": document_id, "tenant_id": f.tenant}
        child = (
            DocumentChunk(**common, chunk_index=0, content="Independent hidden content")
            if child_kind == "chunk"
            else DocumentElement(
                **common,
                element_index=0,
                element_id="first",
                element_type="text",
                text="Independent hidden content",
            )
        )
        session.add(child)
        session.flush()
        child_id = child.id
        floors = [
            intern_requirements(
                session,
                f.project,
                AccessRequirements(frozenset({ScopeRequirement(f.dimension, frozenset({key}))})),
            )
            for key in (f.first, f.second)
        ]
        session.execute(
            text("UPDATE documents SET own_access_tuple_id=:tuple WHERE id=:id"),
            {"tuple": floors[0], "id": document_id},
        )
        session.execute(
            text(f"UPDATE {table} SET own_access_tuple_id=:tuple WHERE id=:id"),
            {"tuple": floors[1], "id": child_id},
        )
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=f.project,
            key_ids=[f.first],
        )
        session.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert session.scalar(text("SELECT id FROM documents WHERE id=:id"), {"id": document_id})
        assert not session.scalar(text(f"SELECT id FROM {table} WHERE id=:id"), {"id": child_id})
        with pytest.raises(DBAPIError, match="not available"):
            admitted_document_payload_evidence(session, f.project, document_id, "export")
    with Session(owner_engine) as session:
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=f.project,
            key_ids=[f.first, f.second],
        )
        # Child projection includes its inherited root floor as well as its own.
        expected = {
            session.scalar(
                text("SELECT access_tuple_id FROM documents WHERE id=:id"), {"id": document_id}
            ),
            session.scalar(
                text(f"SELECT access_tuple_id FROM {table} WHERE id=:id"), {"id": child_id}
            ),
        }
        session.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        captured = admitted_document_payload_evidence(session, f.project, document_id, "export")
        assert captured == expected
        assert all(isinstance(value, uuid.UUID) for value in captured)
    for project, principal, tenant in (
        (uuid.uuid4(), f.principal, f.tenant),
        (f.project, None, f.tenant),
        (f.project, f.principal, uuid.uuid4()),
    ):
        with tenant_scope(tenant), principal_scope(principal), Session(engine) as session:
            with pytest.raises(DBAPIError, match="not available"):
                admitted_document_payload_evidence(session, project, document_id, "export")
    with Session(owner_engine) as session:
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=f.project,
            key_ids=[f.first],
        )
        session.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        with pytest.raises(DBAPIError, match="not available"):
            admitted_document_payload_evidence(session, f.project, document_id, "export")
    if f.tenant is not None:
        # The record boundary rejects cross-tenant children even for an owner.
        with Session(owner_engine) as session:
            with pytest.raises(DBAPIError, match="another tenant"):
                session.execute(
                    text(f"UPDATE {table} SET tenant_id=:tenant WHERE id=:id"),
                    {"tenant": uuid.uuid4(), "id": child_id},
                )
