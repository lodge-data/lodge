"""Reads of another project's records use that project's Main, explicitly.

A project branch is one project's working copy. A person who selects a branch
of project A and then reads project B's types or entities (rule 3 of the shared
ontology: reads see the owner's Main) must not have A's branch id applied to B's
reads. The ambient scope would otherwise decide that by accident: the overlay
predicates happen to find nothing of A's branch in B's rows, but identity
revisions, tombstones and every future branch-keyed table would each have to
get the same accident right.

``owner_main_scope(project_id, session)`` states the contract. Inside it, a read of
``project_id`` runs against Main whenever the selected branch belongs to a
different project, and runs unchanged when the branch is the project's own.
It is a read helper: nothing branch-derived may be written inside it.

Every caller passes its session, so the branch's project is read on that
session's transaction. A branch created earlier in the same transaction is then
recognized as the project's own; a lookup on a separate connection would not see
it, would call it foreign, and would send the project's own branch read to Main.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from sqlmodel import Session

from backend.core.ontology.branch_lookup import branch_project_and_status
from backend.core.ontology.branch_scope import current_project_branch_id, selected_branch_scope

#: branch id -> owning project id. A branch never changes project, so a found
#: answer is valid for the life of the process. A branch that does not exist is
#: not cached, because the id may be created later.
_branch_projects: dict[uuid.UUID, uuid.UUID] = {}
_CACHE_LIMIT = 4096


def _branch_project_id(branch_id: uuid.UUID, session: Session) -> uuid.UUID | None:
    """The project a branch belongs to, or ``None`` when no such branch exists."""

    cached = _branch_projects.get(branch_id)
    if cached is not None:
        return cached
    found = branch_project_and_status(branch_id, session)
    if found is None:
        return None
    if len(_branch_projects) >= _CACHE_LIMIT:
        _branch_projects.clear()
    _branch_projects[branch_id] = found[0]
    return found[0]


def _selected_branch_is_foreign_to(project_id: uuid.UUID, session: Session) -> bool:
    """Whether a branch is selected and it is not one of ``project_id``'s."""

    branch_id = current_project_branch_id()
    return branch_id is not None and _branch_project_id(branch_id, session) != project_id


@contextmanager
def owner_main_scope(project_id: uuid.UUID, session: Session) -> Iterator[None]:
    """Read ``project_id`` on its Main unless the selected branch is its own."""

    if not _selected_branch_is_foreign_to(project_id, session):
        yield
        return
    with selected_branch_scope(None):
        yield


__all__ = ["owner_main_scope"]
