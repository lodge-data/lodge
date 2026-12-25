"""Automation workflow definition-id resolution shared by the agent tools."""

from __future__ import annotations

import uuid

from backend.core.agent.workflow_automation.query_helpers import definition_id_from
from backend.models.pipelines.definitions import ManagedPipelineDefinition


def _definition_archived_or_missing(
    session,
    definition_id: uuid.UUID,
) -> bool:
    """True when the definition row is gone or archived (unusable for the agent)."""
    definition = session.get(ManagedPipelineDefinition, definition_id)
    return definition is None or definition.archived_at is not None


def _resolve_definition_id_with_fallback(
    session,
    definition_id: uuid.UUID | None,
    fallback_workspace_id: str | None,
) -> uuid.UUID | None:
    """Prefer a live fallback when the resolved id points at an archived/missing automation.

    The model sometimes latches onto a stale definition_id from prompt history
    (e.g. an automation the operator just deleted). When that id is
    archived/missing and a different fallback (the open tab) is live, return the
    fallback so the agent operates on the automation the operator actually has
    open instead of resurrecting a deleted one. No retry when the resolved id
    already is the fallback: the single-tab mid-turn race returns a blocker.
    """
    if definition_id is None or fallback_workspace_id is None:
        return definition_id
    if str(definition_id) == str(fallback_workspace_id):
        return definition_id
    if not _definition_archived_or_missing(session, definition_id):
        return definition_id
    fallback_id, _err = definition_id_from({}, fallback_workspace_id)
    if fallback_id is not None and not _definition_archived_or_missing(session, fallback_id):
        return fallback_id
    return definition_id
