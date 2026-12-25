"""Scope checks for Automation Builder managed-pipeline definitions."""

from __future__ import annotations

import uuid

from sqlmodel import select

from backend.core.ontology.branch_scope import (
    current_project_branch_id,
    exact_branch_scope_clause,
)
from backend.core.ontology.branch_visibility import is_main_owned
from backend.models.communications.conversations import ConversationWorkspaceTab
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.workspaces.snapshots import WorkspaceSnapshot

WORKFLOW_AUTOMATION_KIND = "workflow_automation"


def is_fallback_workflow_definition(
    definition_id: uuid.UUID | None,
    fallback_workspace_id: str | None,
) -> bool:
    if not fallback_workspace_id:
        return False
    try:
        return definition_id == uuid.UUID(str(fallback_workspace_id))
    except ValueError:
        return False


def ensure_workflow_automation_definition(
    session,
    definition: ManagedPipelineDefinition | None,
    *,
    allow_legacy_stamp: bool,
) -> bool:
    if definition is None or definition.archived_at is not None:
        return False
    if definition.workspace_kind == WORKFLOW_AUTOMATION_KIND:
        return True
    # Treat an empty string like NULL: an older create path stamped
    # workspace_kind="" instead of leaving it NULL, and both mean "kind not
    # recorded yet". A referenced definition (a chat tab or snapshot already
    # points at it) is provably an automation, so adopt the kind.
    if allow_legacy_stamp and not definition.workspace_kind:
        # Recognising a legacy automation must not be what writes to Main. This
        # runs from opening and querying a definition, not only from editing
        # one, so inside a branch the kind is recognised without a write; the
        # module's own copy-on-write (definitions/branching.ensure_branch_owned)
        # clones the empty kind, and the stamp lands on that branch-owned copy
        # the next time this runs.
        if current_project_branch_id() is not None and is_main_owned(definition):
            return True
        definition.workspace_kind = WORKFLOW_AUTOMATION_KIND
        session.add(definition)
        session.flush()
        return True
    return False


def has_workflow_automation_reference(session, definition_id: uuid.UUID) -> bool:
    tab_id = session.exec(
        select(ConversationWorkspaceTab.id)
        .where(ConversationWorkspaceTab.workspace_kind == WORKFLOW_AUTOMATION_KIND)
        .where(ConversationWorkspaceTab.workspace_id == definition_id)
        .limit(1)
    ).first()
    if tab_id is not None:
        return True
    snapshot_id = session.exec(
        select(WorkspaceSnapshot.id)
        .where(WorkspaceSnapshot.workspace_kind == WORKFLOW_AUTOMATION_KIND)
        .where(WorkspaceSnapshot.workspace_id == definition_id)
        .where(exact_branch_scope_clause(WorkspaceSnapshot))
        .limit(1)
    ).first()
    return snapshot_id is not None
