"""Admit mapping purge writes to protected access inputs.

Archiving an entity, or deleting a relationship or lineage edge, changes the
inputs of any enabled access rule that reads them. The database guard refuses
those statements unless the transaction carries the authority of a current
person, so the purge restores the requesting person's authority around each
guarded statement, exactly as the materializer does when it creates the rows.

The purge worker runs as the table owner, so the person's scope changes what
the guard admits and never which rows a statement can see.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager

from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.modules.permissions.data_access.grant_inputs import grant_input_writer


@contextmanager
def purge_input_write(
    session: Session,
    *,
    project_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    kind: str,
    target_ids: Iterable[uuid.UUID],
) -> Iterator[None]:
    """Run purge statements as ``actor_id``, admitted over exactly ``target_ids``.

    A purge with no requester keeps the worker's own scope. Entering the writer
    without a person would select no principal, which grants no access at all.
    """

    identifiers = tuple(target_ids)
    if actor_id is None or not identifiers:
        yield
        return
    with grant_input_writer(session, project_id, actor_id, kind=kind, target_ids=identifiers):
        yield


def in_worker_scope(callback: Callable[[], None]) -> Callable[[], None]:
    """Run ``callback`` outside the requester's scope, as the worker itself.

    Progress and cancellation checkpoints open their own lifecycle connection,
    which the worker may take only while no person is in scope.
    """

    def run() -> None:
        with principal_scope(None):
            callback()

    return run
