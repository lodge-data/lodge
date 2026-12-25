"""CRUD + tree helpers for ``glossary_terms``.

Kept as a plain service module — rules for status transitions live
here (not in the API surface) so any future caller (bulk import,
assignment sync, etc.) obeys the same validation without
re-implementing it.

Branch scope is decided by ``project_id``, which the model allows to be
NULL:

  - ``project_id IS NULL`` is tenant-wide vocabulary. It belongs to no
    project, therefore to no project branch: a working copy of it could
    neither be recorded (branch changes are project-keyed) nor merged. Nor
    may a branch simply write it: editing tenant-wide vocabulary from inside
    a branch would change every other project's glossary with no review and
    nothing to undo at merge. That edit is refused, and the error says to
    switch to Main.
  - ``project_id`` set makes the term a project resource, which forks into a
    branch working copy on first edit like any other.
"""

from __future__ import annotations

import uuid
from typing import Any, Optional

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import (
    BranchScopeViolation,
    current_project_branch_id,
)
from backend.models.knowledge.glossary_terms import GlossaryTerm
from backend.models.projects.projects import get_project_tenant_id
from backend.modules.project_branches.copy_on_write import (
    branch_kind_scope_clause,
    ensure_working_copy,
    record_branch_deletion,
    visible_row_for_kind,
)

TERM_STATUSES: tuple[str, ...] = ("approved", "proposed", "deprecated")

# ``glossary_terms`` carries ``project_branch_id`` but is not a registered
# asset kind, so it names its own branch resource kind for the kind-explicit
# copy-on-write helpers.
GLOSSARY_TERM_RESOURCE_KIND = "glossary_term"


def _require_branch_writable(row: GlossaryTerm) -> None:
    """Refuse a branch write to tenant-wide vocabulary, saying why.

    ``BranchScopeViolation`` rather than a bespoke error: the term exists and
    the caller is authorized, the checked-out scope is simply the wrong place
    to change it, which is exactly what that exception means everywhere else.
    """

    if current_project_branch_id() is not None and row.project_id is None:
        raise BranchScopeViolation(
            f"glossary term {row.id} is tenant-wide and belongs to no project branch; "
            "switch to Main to change it"
        )


class UnknownTermStatusError(ValueError):
    """Raised when a caller passes a status we don't recognize."""


def _validate_status(status: str) -> None:
    if status not in TERM_STATUSES:
        raise UnknownTermStatusError(
            f"Unknown status {status!r}. Valid: {', '.join(TERM_STATUSES)}"
        )


def create_term(
    session: Session,
    *,
    term: str,
    definition: Optional[str] = None,
    project_id: Optional[uuid.UUID] = None,
    parent_id: Optional[uuid.UUID] = None,
    owner_id: Optional[uuid.UUID] = None,
    status: str = "approved",
    tenant_id: Optional[uuid.UUID] = None,
) -> GlossaryTerm:
    """Create one term. ``project_id=None`` makes it tenant-wide."""
    _validate_status(status)
    if tenant_id is None and project_id is not None:
        tenant_id = get_project_tenant_id(session, project_id)
    row = GlossaryTerm(
        tenant_id=tenant_id,
        project_id=project_id,
        parent_id=parent_id,
        term=term,
        definition=definition,
        owner_id=owner_id,
        status=status,
    )
    session.add(row)
    session.flush()
    return row


def update_term(
    session: Session,
    term_id: uuid.UUID,
    *,
    term: Optional[str] = None,
    definition: Optional[str] = None,
    parent_id: Optional[uuid.UUID] = None,
    owner_id: Optional[uuid.UUID] = None,
    status: Optional[str] = None,
    tenant_id: Optional[uuid.UUID] = None,
    unset_parent: bool = False,
) -> Optional[GlossaryTerm]:
    """Partial update. Tenant scope enforced on the read.

    ``unset_parent=True`` explicitly clears the parent (promotes to
    root). Without that, passing ``parent_id=None`` is a no-op —
    otherwise there'd be no way to distinguish "don't change" from
    "set to null".
    """
    if status is not None:
        _validate_status(status)
    row = _scoped_term(session, term_id, tenant_id=tenant_id)
    if row is None:
        return None
    _require_branch_writable(row)
    # Editing a project term still inherited from Main is rejected at flush
    # while a branch is checked out, so fork it here. On Main this returns the
    # row unchanged.
    row = ensure_working_copy(
        session,
        row,
        resource_kind=GLOSSARY_TERM_RESOURCE_KIND,
        display_name=row.term,
    )
    if term is not None:
        row.term = term
    if definition is not None:
        row.definition = definition
    if parent_id is not None:
        row.parent_id = parent_id
    elif unset_parent:
        row.parent_id = None
    if owner_id is not None:
        row.owner_id = owner_id
    if status is not None:
        row.status = status
    session.add(row)
    session.flush()
    return row


def delete_term(
    session: Session,
    term_id: uuid.UUID,
    *,
    tenant_id: Optional[uuid.UUID] = None,
) -> bool:
    """Hard-delete. Children re-parent to NULL via ON DELETE SET NULL
    at the schema layer — deleting a category doesn't nuke its leaves."""
    row = _scoped_term(session, term_id, tenant_id=tenant_id)
    if row is None:
        return False
    _require_branch_writable(row)
    # Inside a branch this tombstones the term for the branch instead of
    # destroying Main's row; merge carries the removal to Main.
    record_branch_deletion(
        session,
        row,
        resource_kind=GLOSSARY_TERM_RESOURCE_KIND,
        display_name=row.term,
    )
    session.flush()
    return True


def _scoped_term(
    session: Session,
    term_id: uuid.UUID,
    *,
    tenant_id: Optional[uuid.UUID],
) -> Optional[GlossaryTerm]:
    """Resolve a caller-supplied term id, then re-check the tenant.

    The tenant check stays out of the shared resolver so a cross-tenant id
    still resolves to nothing, including when the branch holds a working copy.
    """

    row = visible_row_for_kind(
        session,
        GlossaryTerm,
        term_id,
        resource_kind=GLOSSARY_TERM_RESOURCE_KIND,
    )
    if row is None or row.tenant_id != tenant_id:
        return None
    return row


def get_term(
    session: Session,
    term_id: uuid.UUID,
    *,
    tenant_id: Optional[uuid.UUID] = None,
) -> Optional[GlossaryTerm]:
    return _scoped_term(session, term_id, tenant_id=tenant_id)


def list_terms(
    session: Session,
    *,
    project_id: Optional[uuid.UUID] = None,
    include_tenant_wide: bool = True,
    status: Optional[str] = None,
    tenant_id: Optional[uuid.UUID] = None,
) -> list[GlossaryTerm]:
    """Return terms in the given scope.

    ``project_id=None`` returns only tenant-wide rows (the shared
    canonical glossary). Passing a project id returns that project's
    terms; when ``include_tenant_wide=True`` the tenant-wide rows
    are included too, so the project view reads the full effective
    glossary without a second round-trip.
    """
    if tenant_id is None and project_id is not None:
        tenant_id = get_project_tenant_id(session, project_id)
    stmt = (
        select(GlossaryTerm)
        .where(
            branch_kind_scope_clause(GlossaryTerm, resource_kind=GLOSSARY_TERM_RESOURCE_KIND)
        )
        .order_by(col(GlossaryTerm.term).asc())
    )
    if tenant_id is None:
        stmt = stmt.where(col(GlossaryTerm.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(GlossaryTerm.tenant_id) == tenant_id)
    if project_id is not None:
        if include_tenant_wide:
            stmt = stmt.where(
                (col(GlossaryTerm.project_id) == project_id)
                | (col(GlossaryTerm.project_id).is_(None))
            )
        else:
            stmt = stmt.where(col(GlossaryTerm.project_id) == project_id)
    else:
        stmt = stmt.where(col(GlossaryTerm.project_id).is_(None))
    if status is not None:
        stmt = stmt.where(col(GlossaryTerm.status) == status)
    return list(session.scalars(stmt).all())


def term_tree(
    session: Session,
    *,
    project_id: Optional[uuid.UUID] = None,
    include_tenant_wide: bool = True,
    tenant_id: Optional[uuid.UUID] = None,
) -> list[dict[str, Any]]:
    """Group terms into their parent/child tree.

    Returns a forest: ``[{term: GlossaryTerm, children: [...]}]``.
    Terms whose parent isn't in the result set are treated as roots
    (useful when project_id-scoped listings don't include a
    tenant-wide parent, etc.).
    """
    rows = list_terms(
        session,
        project_id=project_id,
        include_tenant_wide=include_tenant_wide,
        tenant_id=tenant_id,
    )
    by_id: dict[uuid.UUID, dict[str, Any]] = {r.id: {"term": r, "children": []} for r in rows}
    roots: list[dict[str, Any]] = []
    for r in rows:
        node = by_id[r.id]
        parent_node = by_id.get(r.parent_id) if r.parent_id else None
        if parent_node is None:
            roots.append(node)
        else:
            parent_node["children"].append(node)
    return roots
