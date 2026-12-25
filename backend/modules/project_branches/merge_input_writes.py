"""Admit exact branch-merge inputs using the initiating person's current authority."""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Iterator
from contextlib import contextmanager

from sqlmodel import Session

from backend.models.project_branches import ProjectBranchMergeRun
from backend.modules.permissions.data_access.grant_inputs import (
    grant_input_writer,
    lock_grant_input_writes,
)


def merge_input_actor(run: ProjectBranchMergeRun | None) -> uuid.UUID | None:
    """Only a person's signed-in merge carries their input authority.

    A programmatic merge grant does not delegate the key owner's policy authority.
    """
    if run is None or run.lease_token is None or run.action != "merge" or run.requested_by is None:
        return None
    via = (run.report or {}).get("requested_via") or {}
    if (
        via.get("channel") != "session"
        or via.get("principal_kind") != "user"
        or via.get("principal_id") != str(run.requested_by)
    ):
        return None
    return run.requested_by


def lock_merge_inputs(session: Session, run: ProjectBranchMergeRun | None) -> None:
    """Take the access lock before the merge or its recovery takes row locks."""
    if run is not None and merge_input_actor(run) is not None:
        lock_grant_input_writes(session, run.project_id)


@contextmanager
def merge_input_write(
    session: Session,
    run: ProjectBranchMergeRun | None,
    kind: str,
    identifiers: Iterable[uuid.UUID],
) -> Iterator[None]:
    """Register the caller's current permissions for these exact records and transaction."""
    actor_id = merge_input_actor(run)
    ids = tuple(identifiers)
    if run is None or actor_id is None or not ids:
        yield
        return
    with grant_input_writer(session, run.project_id, actor_id, kind=kind, target_ids=ids):
        yield
