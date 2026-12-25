"""Caller-side helper to enqueue a reextract job.

The api process and the agent tool import this; the dramatiq actor
itself lives in :mod:`backend.workers.documents.workspace_reextract`
(loaded by the worker process, not the api). The helper imports the
actor lazily so the api doesn't depend on the worker module being
loadable in test contexts.

Raises on enqueue failure. Callers must not report a clean save/edit
success while the materialized workspace text and search index are known
to be stale.
"""

from __future__ import annotations

import uuid

from backend.core.ontology.branch_scope import current_project_branch_id, selected_branch_scope


def enqueue_reextract(
    workspace_id: uuid.UUID | str,
    *,
    project_branch_id: uuid.UUID | None = None,
) -> None:
    """Queue a reextract job for ``workspace_id``. Idempotent on the
    Redis side — Lodge's dramatiq broker dedupes identical messages
    within a short window via the standard dramatiq message-id key."""
    wid = str(workspace_id)
    from backend.workers.documents.workspace_reextract import (
        reextract_workspace_text,
    )

    scope = (
        project_branch_id if project_branch_id is not None else current_project_branch_id()
    )
    with selected_branch_scope(scope):
        reextract_workspace_text.send(wid, str(scope) if scope is not None else None)
