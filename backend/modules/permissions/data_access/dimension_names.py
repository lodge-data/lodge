"""The one place that resolves the dimensions and keys a project names.

A dimension belongs to a tenant. Each project reaches it through a name binding
(``access_dimension_names``): the name the project's rules, mappings and agents
use. Stored keys are qualified by the administering project
(``<project id>/<key>``), so the stored key is never what a project types.
Every lookup of a dimension or key "within a project" goes through this module
instead of comparing stored keys or administering projects directly, so
unifying two projects' dimensions leaves every name resolving.
"""

from __future__ import annotations

import re
import uuid

from sqlalchemy import text
from sqlmodel import Session

_QUALIFIED = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/")


def is_qualified(stored_key: str) -> bool:
    return _QUALIFIED.match(stored_key) is not None


def dimension_in_project(dimension: str, project: str) -> str:
    """SQL condition: the project may name ``dimension`` (a column or bind parameter)."""
    return f"lodge_access_dimension_in_project({dimension}, {project})"


def dimension_named_by(dimension: str, project: str) -> str:
    """SQL condition: ``dimension`` is one the project names, found from its bindings.

    Same answer as ``dimension_in_project``, which a filter over every dimension
    calls once per row; this reads only the project's own bindings.
    """
    return f"{dimension} IN (SELECT lodge_access_project_dimension_ids({project}))"


def key_in_project(key: str, project: str) -> str:
    """SQL condition: the project may name ``key`` through its dimension."""
    return f"lodge_access_key_in_project({key}, {project})"


def local_key_sql(column: str) -> str:
    """SQL expression for the name a project uses for the dimension stored under ``column``."""
    return f"lodge_access_local_key({column})"


def function_exists(session: Session, signature: str) -> bool:
    """Whether a database function is installed; revisions add them as a release rolls out."""
    return bool(
        session.scalar(
            text("SELECT to_regprocedure(:signature) IS NOT NULL"), {"signature": signature}
        )
    )


def vocabulary_active(session: Session) -> bool:
    """Whether the tenant-wide vocabulary is active (activation revision applied).

    Until then keys are stored as written and only name-based resolution is in
    force, so tenant-wide dimensions and unification wait for activation.
    """
    return function_exists(session, "public.lodge_unify_access_dimensions(uuid,uuid[],text,text)")


def vocabulary_partners(session: Session, project_id: uuid.UUID) -> list[uuid.UUID]:
    """Projects of the same organization that share a dimension, or its keys, with this one."""
    if not function_exists(session, "public.lodge_access_vocabulary_partners(uuid)"):
        return []
    return list(
        session.scalars(
            text("SELECT public.lodge_access_vocabulary_partners(:project)"),
            {"project": project_id},
        )
    )


def project_shares_vocabulary(session: Session, project_id: uuid.UUID) -> bool:
    """Whether moving the project would cut dimensions or tuples it shares with others."""
    if not function_exists(session, "public.lodge_access_project_shares_vocabulary(uuid)"):
        return False
    return bool(
        session.scalar(
            text("SELECT public.lodge_access_project_shares_vocabulary(:project)"),
            {"project": project_id},
        )
    )


def project_name(session: Session, project_id: uuid.UUID | None) -> str | None:
    return session.scalar(text("SELECT name FROM projects WHERE id = :id"), {"id": project_id})


def resolve_dimension(session: Session, project_id: uuid.UUID, name: str) -> uuid.UUID | None:
    """The dimension ``project_id`` names ``name``, or None."""
    return session.scalar(
        text("SELECT lodge_access_dimension_id(:project, :name)"),
        {"project": project_id, "name": name},
    )


def resolve_key(session: Session, project_id: uuid.UUID, name: str, value: str) -> uuid.UUID | None:
    """The key with normalized ``value`` in the dimension the project names ``name``."""
    return session.scalar(
        text(
            "SELECT k.id FROM access_keys k "
            "WHERE k.dimension_id = lodge_access_dimension_id(:project, :name) AND k.value = :value"
        ),
        {"project": project_id, "name": name, "value": value},
    )


def project_names(session: Session, project_id: uuid.UUID) -> dict[str, uuid.UUID]:
    """Every name the project uses, and the dimension each resolves to."""
    rows = session.execute(
        text(
            "SELECT n.name, n.dimension_id FROM access_dimension_names n "
            "WHERE n.project_id = :project"
        ),
        {"project": project_id},
    )
    return {name: dimension_id for name, dimension_id in rows}
