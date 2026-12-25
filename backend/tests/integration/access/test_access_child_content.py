"""Child content inherits its actual parent's record policy on ordinary SQL."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.communications.conversations import Conversation, Message
from backend.models.documents.workspace_attachments import DocumentWorkspaceAttachment
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.pipelines.definitions import (
    ManagedPipelineDefinition,
    ManagedPipelineNode,
    ManagedPipelineTrigger,
)
from backend.modules.permissions.data_access.store import (
    intern_requirements,
    replace_principal_grants,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.data_access import access_fixture as access_fixture


@pytest.mark.parametrize("kind", ["attachment", "node", "trigger", "message"])
def test_child_sql_requires_current_parent_access(kind, engine, owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        if kind == "attachment":
            parent = DocumentWorkspace(project_id=f.project, tenant_id=f.tenant, name="Document")
            session.add(parent)
            session.flush()
            child = DocumentWorkspaceAttachment(
                project_id=f.project,
                tenant_id=f.tenant,
                workspace_id=parent.id,
                blob_key="test/attachment",
                filename="attachment.txt",
                content_type="text/plain",
                size_bytes=4,
            )
        elif kind in {"node", "trigger"}:
            parent = ManagedPipelineDefinition(
                project_id=f.project, tenant_id=f.tenant, name="Pipeline"
            )
            session.add(parent)
            session.flush()
            child = (
                ManagedPipelineNode(
                    project_id=f.project,
                    tenant_id=f.tenant,
                    definition_id=parent.id,
                    node_key="node",
                    node_type="transform_run",
                    display_name="Node",
                )
                if kind == "node"
                else ManagedPipelineTrigger(
                    project_id=f.project,
                    tenant_id=f.tenant,
                    definition_id=parent.id,
                    trigger_key="manual",
                    trigger_type="manual",
                    display_name="Manual",
                )
            )
        else:
            parent = Conversation(
                project_id=f.project,
                tenant_id=f.tenant,
                user_id=uuid.UUID(f.principal.principal_id),
            )
            session.add(parent)
            session.flush()
            child = Message(
                tenant_id=f.tenant, conversation_id=parent.id, role="user", content="Secret"
            )
        session.add(child)
        session.flush()
        parent_table, child_table, child_id, parent_id = (
            parent.__tablename__,
            child.__tablename__,
            child.id,
            parent.id,
        )
        payload = session.scalar(
            text(f"SELECT to_jsonb(original)::text FROM {child_table} original WHERE id=:id"),
            {"id": child_id},
        )
        requirement = intern_requirements(
            session,
            f.project,
            AccessRequirements(frozenset({ScopeRequirement(f.dimension, frozenset({f.first}))})),
        )
        session.execute(
            text(f"UPDATE {parent_table} SET own_access_tuple_id=:tuple WHERE id=:id"),
            {"tuple": requirement, "id": parent_id},
        )
        session.commit()
    try:
        with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
            assert (
                session.scalar(text(f"SELECT id FROM {child_table} WHERE id=:id"), {"id": child_id})
                is None
            )
            assert (
                session.execute(
                    text(f"DELETE FROM {child_table} WHERE id=:id RETURNING id"), {"id": child_id}
                ).first()
                is None
            )
            assert (
                session.execute(
                    text(f"UPDATE {child_table} SET updated_at=now() WHERE id=:id RETURNING id"),
                    {"id": child_id},
                ).first()
                is None
            )
            with pytest.raises(DBAPIError, match="row-level security"):
                session.execute(
                    text(
                        f"INSERT INTO {child_table} SELECT "
                        f"(jsonb_populate_record(NULL::{child_table}, "
                        "CAST(:payload AS jsonb)||jsonb_build_object('id',CAST(:new AS text)))).*"
                    ),
                    {"new": uuid.uuid4(), "payload": payload},
                )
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
            assert (
                session.scalar(text(f"SELECT id FROM {child_table} WHERE id=:id"), {"id": child_id})
                == child_id
            )
            assert (
                session.execute(
                    text(f"UPDATE {child_table} SET updated_at=now() WHERE id=:id RETURNING id"),
                    {"id": child_id},
                ).scalar()
                == child_id
            )
        with Session(owner_engine) as session:
            replace_principal_grants(
                session, f.project, f.principal, source_kind="direct", source_id=f.project
            )
            session.commit()
        with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
            assert (
                session.scalar(text(f"SELECT id FROM {child_table} WHERE id=:id"), {"id": child_id})
                is None
            )
    finally:
        with Session(owner_engine) as session:
            session.execute(text(f"DELETE FROM {parent_table} WHERE id=:id"), {"id": parent_id})
            session.commit()
