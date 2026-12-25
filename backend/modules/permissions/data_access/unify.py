"""Unifying project dimensions into one tenant dimension.

Two projects each defined a ``pii`` dimension. Unifying them keeps one dimension
whose keys, grants, authorities, rules and requirements are the union of both, so
a person who held either project's key holds the unified key and a record that
required either now requires the unified key. The database rewrites everything in
one transaction (``lodge_unify_access_dimensions``); this module is the part that
checks the caller may do it.

The caller needs authority over every project that uses any of the dimensions:
the grant, assign and remove authority over each dimension in that project, and
remove authority over each sealed key. A sealed key stays sealed. When two keys
with the same value merge and either is sealed, the sealed key is the one that
survives, so its two-person removal rules (``sealed_requirements``) carry over
unchanged to the unified key.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.modules.permissions.data_access.admin_writes import (
    authorize_admin_read,
    authorize_admin_transaction,
)
from backend.modules.permissions.data_access.authority import (
    Action,
    Actor,
    AuthorityRequired,
    Need,
    require,
)
from backend.modules.permissions.data_access.dimension_names import (
    project_name,
    vocabulary_active,
)
from backend.modules.permissions.data_access.vocabulary import (
    VocabularyError,
    VocabularyInUse,
    VocabularyNotFound,
    normalize_value,
)

OPERATION = "vocabulary.unify"


def _tenant_projects(
    session: Session, actor: Actor, tenant_id: uuid.UUID | None
) -> dict[uuid.UUID, str]:
    """The tenant's projects by name, each registered for reading.

    The database shows access rows only to a reader holding a receipt for the row's
    project, so every read of the vocabulary starts here.
    """
    projects = session.execute(
        text(
            "SELECT id, name FROM projects WHERE tenant_id IS NOT DISTINCT FROM :tenant "
            "ORDER BY name, id"
        ),
        {"tenant": tenant_id},
    ).all()
    for project_id, _name in projects:
        authorize_admin_read(session, project_id, actor.user_id)
    return {project_id: name for project_id, name in projects}


def tenant_dimensions(
    session: Session, actor: Actor, tenant_id: uuid.UUID | None
) -> list[dict[str, Any]]:
    """Every ordinary dimension of the tenant, with the projects that use each."""
    names = _tenant_projects(session, actor, tenant_id)
    rows = session.execute(
        text(
            "SELECT d.id, d.kind, d.name, lodge_access_local_key(d.key), d.qualified, "
            "d.case_sensitive, d.project_id, "
            "(SELECT count(*) FROM access_keys k WHERE k.dimension_id = d.id), "
            "(SELECT count(*) FROM access_keys k WHERE k.dimension_id = d.id AND k.sealed), "
            "ARRAY(SELECT n.project_id FROM access_dimension_names n "
            "WHERE n.dimension_id = d.id ORDER BY n.project_id), "
            "ARRAY(SELECT n.name FROM access_dimension_names n "
            "WHERE n.dimension_id = d.id ORDER BY n.project_id) "
            "FROM access_dimensions d WHERE d.project_id = ANY(:projects) "
            "AND NOT lodge_access_dimension_is_system(d.key) ORDER BY d.kind, d.name, d.id"
        ),
        {"projects": list(names)},
    )
    return [
        {
            "id": row[0],
            "kind": row[1],
            "name": row[2],
            "key": row[3],
            "tenant_wide": not row[4],
            "case_sensitive": row[5],
            "administering_project_id": row[6],
            "key_count": row[7],
            "sealed_key_count": row[8],
            "projects": [
                {"project_id": project, "project_name": names.get(project, ""), "key": key}
                for project, key in zip(row[9], row[10], strict=True)
            ],
        }
        for row in rows
    ]


def unify_dimensions(
    session: Session,
    actor: Actor,
    *,
    tenant_id: uuid.UUID | None,
    survivor_id: uuid.UUID,
    merged_ids: list[uuid.UUID],
    key: str,
    name: str,
) -> dict[str, Any]:
    """Merge ``merged_ids`` into ``survivor_id`` and key the result ``key`` tenant-wide.

    Raises ``AuthorityRequired`` unless the caller holds authority over every
    project involved, ``VocabularyNotFound`` for a dimension that does not exist,
    ``VocabularyInUse`` while access updates or pending changes block the merge,
    and ``VocabularyError`` for dimensions that cannot be combined.
    """
    if not vocabulary_active(session):
        raise VocabularyInUse(
            "Combining dimensions becomes available when this release finishes activating."
        )
    _tenant_projects(session, actor, tenant_id)
    wanted = [survivor_id, *merged_ids]
    found = session.scalars(
        text(
            "SELECT d.id FROM access_dimensions d JOIN projects p ON p.id = d.project_id "
            "WHERE d.id = ANY(:ids) AND p.tenant_id IS NOT DISTINCT FROM :tenant"
        ),
        {"ids": wanted, "tenant": tenant_id},
    ).all()
    if set(found) != set(wanted):
        raise VocabularyNotFound("dimension not found")
    projects = list(
        session.scalars(
            text(
                "SELECT DISTINCT project_id FROM access_dimension_names "
                "WHERE dimension_id = ANY(:ids) ORDER BY project_id"
            ),
            {"ids": wanted},
        )
    )
    outside = session.scalar(
        text(
            "SELECT project_id FROM access_key_authorities WHERE dimension_id = ANY(:ids) "
            "AND project_id <> ALL(:projects) LIMIT 1"
        ),
        {"ids": wanted, "projects": projects},
    )
    if outside is not None:
        raise VocabularyInUse(
            "A project that does not use these dimensions still holds authority over them. "
            "Remove that authority before combining."
        )
    for project_id in projects:
        _require_authority(session, actor, project_id, wanted)
    for project_id in projects:
        authorize_admin_transaction(
            session, project_id, actor.user_id, operation=OPERATION, targets=[str(survivor_id)]
        )
    try:
        result = session.scalar(
            text(
                "SELECT lodge_unify_access_dimensions("
                ":survivor, CAST(:merged AS uuid[]), :key, :name)"
            ),
            {
                "survivor": survivor_id,
                "merged": [str(identifier) for identifier in merged_ids],
                "key": normalize_value(key),
                "name": name.strip(),
            },
        )
    except DBAPIError as exc:
        raise _translate(exc) from exc
    if not isinstance(result, dict):
        raise VocabularyError("Combining dimensions returned nothing")
    return result


class CombineAuthorityRequired(AuthorityRequired):
    """Names the project whose managers must add the caller, which the generic text cannot."""

    def __init__(self, missing, project: str) -> None:
        super().__init__(missing)
        actions = sorted({need.action.value for need, _label in missing})
        self.args = (
            f"To combine these dimensions you need authority to {', '.join(actions)} labels "
            f"in {project}. Ask an administrator to add you as a manager of its dimensions "
            "first.",
        )


def _require_authority(
    session: Session, actor: Actor, project_id: uuid.UUID, dimensions: list[uuid.UUID]
) -> None:
    """The grant, assign and remove authority this project's holders use on the dimensions."""
    bound = [
        row[0]
        for row in session.execute(
            text(
                "SELECT dimension_id FROM access_dimension_names "
                "WHERE project_id = :project AND dimension_id = ANY(:ids)"
            ),
            {"project": project_id, "ids": dimensions},
        )
    ]
    needs = {
        Need(action, dimension)
        for dimension in bound
        for action in (Action.GRANT, Action.ASSIGN, Action.REMOVE)
    }
    sealed = session.execute(
        text("SELECT id, dimension_id FROM access_keys WHERE dimension_id = ANY(:ids) AND sealed"),
        {"ids": bound},
    )
    needs.update(Need(Action.REMOVE, dimension, key) for key, dimension in sealed)
    try:
        require(session, project_id, actor, needs)
    except AuthorityRequired as exc:
        raise CombineAuthorityRequired(
            exc.missing, project_name(session, project_id) or "a project"
        ) from exc


def _translate(exc: DBAPIError) -> Exception:
    code = getattr(exc.orig, "pgcode", None)
    message = getattr(getattr(exc.orig, "diag", None), "message_primary", None) or str(exc.orig)
    if code == "55006":
        return VocabularyInUse(message)
    if code == "22023":
        return VocabularyError(message)
    if code == "57014":
        return VocabularyInUse(
            "These dimensions are too large to combine in one step. Combine fewer at a time."
        )
    if code == "42501":
        return PermissionError(message)
    if code == "23505":
        constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None) or ""
        if "access_dimensions" in constraint and "key" in constraint:
            return VocabularyError("A dimension with that tenant key already exists")
        return VocabularyInUse("These dimensions changed while combining them. Try again.")
    return exc
