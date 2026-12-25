"""Dimensions and their keys: the vocabulary rules and grants are written in.

Creating a dimension or key grants nobody anything, so the API administers them
directly. The database keeps them consistent (project, tenant and kind) and
refuses to delete one a rule, tuple or grant still uses.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from backend.modules.permissions.data_access.dimension_names import (
    dimension_in_project,
    dimension_named_by,
    is_qualified,
    key_in_project,
    local_key_sql,
    project_name,
    vocabulary_active,
)

DimensionKind = Literal["scope", "marking"]
# Holds the marking that keeps a new record hidden until it has been classified.
RESERVED_DIMENSION_KEY = "lodge_system"


class VocabularyError(ValueError):
    """A dimension or key request the vocabulary refuses."""


class VocabularyNotFound(VocabularyError):
    pass


class VocabularyInUse(VocabularyError):
    pass


@dataclass(frozen=True)
class Dimension:
    id: uuid.UUID
    kind: DimensionKind
    key: str
    name: str
    key_count: int
    case_sensitive: bool = False
    qualified: bool = True
    tenant_key: str = ""
    administering_project_id: uuid.UUID | None = None
    project_count: int = 1


@dataclass(frozen=True)
class Key:
    id: uuid.UUID
    dimension_id: uuid.UUID
    value: str
    name: str
    sealed: bool = False


def normalize_value(value: object, *, case_sensitive: bool = False) -> str:
    """Trim values and, unless the dimension preserves case, fold their case."""
    normalized = str(value).strip()
    if not case_sensitive:
        normalized = normalized.casefold()
    if not normalized:
        raise VocabularyError("a key value cannot be empty")
    return normalized


class ValueNormalizer:
    """One metadata read for the dimension modes used by an evaluation batch."""

    def __init__(self, session: Session, project_id: uuid.UUID) -> None:
        self._session = session
        self._project = project_id
        self._modes: dict[uuid.UUID, bool] | None = None

    def __call__(self, dimension_id: uuid.UUID, value: object) -> str:
        if self._modes is None:
            self._modes = {
                identifier: mode
                for identifier, mode in self._session.execute(
                    text(
                        "SELECT id,case_sensitive FROM access_dimensions WHERE "
                        + dimension_named_by("id", ":p")
                    ),
                    {"p": self._project},
                ).all()
            }
        if dimension_id not in self._modes:
            raise VocabularyNotFound("dimension not found in this project")
        return normalize_value(value, case_sensitive=self._modes[dimension_id])


def _clean(name: str, label: str) -> str:
    cleaned = name.strip()
    if not cleaned:
        raise VocabularyError(f"{label} cannot be empty")
    return cleaned


_DIMENSION_COLUMNS = (
    f"d.id, d.kind, {local_key_sql('d.key')}, d.name, "
    "(SELECT count(*) FROM access_keys k WHERE k.dimension_id = d.id), d.case_sensitive, "
    "d.qualified, d.key, d.project_id, "
    "(SELECT count(DISTINCT n.project_id) FROM access_dimension_names n "
    "WHERE n.dimension_id = d.id)"
)


def list_dimensions(session: Session, project_id: uuid.UUID) -> list[Dimension]:
    rows = session.execute(
        text(
            f"SELECT {_DIMENSION_COLUMNS} FROM access_dimensions d "
            f"WHERE {dimension_in_project('d.id', ':project')} "
            "AND NOT lodge_access_dimension_is_system(d.key) ORDER BY d.kind, d.name"
        ),
        {"project": project_id},
    )
    return [Dimension(*row) for row in rows]


def get_dimension(session: Session, project_id: uuid.UUID, dimension_id: uuid.UUID) -> Dimension:
    row = session.execute(
        text(
            f"SELECT {_DIMENSION_COLUMNS} FROM access_dimensions d WHERE d.id = :id AND "
            f"{dimension_in_project('d.id', ':project')} "
            "AND NOT lodge_access_dimension_is_system(d.key)"
        ),
        {"id": dimension_id, "project": project_id},
    ).one_or_none()
    if row is None:
        raise VocabularyNotFound("dimension not found")
    return Dimension(*row)


def create_dimension(
    session: Session,
    project_id: uuid.UUID,
    *,
    kind: DimensionKind,
    key: str,
    name: str,
    identifier: uuid.UUID | None = None,
    case_sensitive: bool = False,
    tenant_wide: bool = False,
) -> Dimension:
    """Create a dimension named ``key`` in the project.

    A project dimension is stored under ``<project id>/<key>``, which keeps its
    name private to the project. ``tenant_wide`` stores the bare key instead: the
    dimension then belongs to the whole tenant, and a second one cannot share its
    key.
    """
    if kind not in ("scope", "marking"):
        raise VocabularyError("a dimension is a scope or a marking")
    key, name = normalize_value(key), _clean(name, "name")
    if tenant_wide and is_qualified(key):
        raise VocabularyError("A tenant-wide key cannot look like a project key")
    if tenant_wide and not vocabulary_active(session):
        raise VocabularyInUse(
            "Organization-wide dimensions become available when this release finishes activating."
        )
    if session.scalar(text("SELECT lodge_access_dimension_is_system(:key)"), {"key": key}):
        raise VocabularyError(f"{key} is reserved for Lodge")
    try:
        with session.begin_nested():
            dimension_id = session.execute(
                text(
                    "INSERT INTO access_dimensions("
                    "id,tenant_id,project_id,kind,key,name,case_sensitive,qualified) "
                    "SELECT :identifier,tenant_id,id,:kind,:key,:name,:case_sensitive,:qualified "
                    "FROM projects WHERE id = :project "
                    "RETURNING id"
                ),
                {
                    "identifier": identifier or uuid.uuid4(),
                    "kind": kind,
                    "key": key,
                    "name": name,
                    "project": project_id,
                    "case_sensitive": case_sensitive,
                    "qualified": not tenant_wide,
                },
            ).scalar_one()
    except IntegrityError as exc:
        raise VocabularyError(f"a dimension named {key} already exists") from exc
    return get_dimension(session, project_id, dimension_id)


def _require_administering(session: Session, dimension: Dimension, project_id: uuid.UUID) -> None:
    """A dimension shared by several projects is changed only by the project that owns it.

    Deleting or renaming it from a project that merely uses it would remove the
    other projects' names for it.
    """
    if dimension.project_count > 1 and dimension.administering_project_id != project_id:
        owner = project_name(session, dimension.administering_project_id)
        raise VocabularyInUse(
            f"This dimension is shared by {dimension.project_count} projects. "
            f"Change it from {owner or 'the project that administers it'}, "
            "which administers it."
        )


def rename_dimension(
    session: Session, project_id: uuid.UUID, dimension_id: uuid.UUID, *, name: str
) -> Dimension:
    _require_administering(session, get_dimension(session, project_id, dimension_id), project_id)
    session.execute(
        text("UPDATE access_dimensions SET name = :name, updated_at = now() WHERE id = :id"),
        {"name": _clean(name, "name"), "id": dimension_id},
    )
    return get_dimension(session, project_id, dimension_id)


def delete_dimension(session: Session, project_id: uuid.UUID, dimension_id: uuid.UUID) -> None:
    dimension = get_dimension(session, project_id, dimension_id)
    _require_administering(session, dimension, project_id)
    if dimension.key_count:
        raise VocabularyInUse("Delete the dimension's keys first.")
    _delete(session, "DELETE FROM access_dimensions WHERE id = :id", dimension_id)


def list_keys(session: Session, project_id: uuid.UUID, dimension_id: uuid.UUID) -> list[Key]:
    get_dimension(session, project_id, dimension_id)
    rows = session.execute(
        text(
            "SELECT id, dimension_id, value, name, sealed FROM access_keys "
            "WHERE dimension_id = :id ORDER BY name, value"
        ),
        {"id": dimension_id},
    )
    return [Key(*row) for row in rows]


def create_key(
    session: Session,
    project_id: uuid.UUID,
    dimension_id: uuid.UUID,
    *,
    value: str,
    name: str | None = None,
    sealed: bool = False,
    identifier: uuid.UUID | None = None,
) -> Key:
    """Create a key, or return the existing key for the same value.

    A caller that names the new key's `identifier` (a drafted change that refers
    to the key before it exists) gets an error instead when the value is taken.
    """
    dimension = get_dimension(session, project_id, dimension_id)
    if sealed and dimension.kind != "marking":
        raise VocabularyError("Only a marking can be sealed")
    value = normalize_value(value, case_sensitive=dimension.case_sensitive)
    key_id = ensure_key(
        session,
        project_id,
        dimension_id,
        value,
        name=name or value,
        sealed=sealed,
        identifier=identifier,
    )
    if identifier is not None and key_id != identifier:
        raise VocabularyError(f"a key with the value {value} already exists in this dimension")
    saved = _require_key(session, project_id, dimension_id, key_id)
    if saved.sealed != sealed:
        raise VocabularyError("Sealed mode is fixed when a marking is created")
    return saved


def ensure_key(
    session: Session,
    project_id: uuid.UUID,
    dimension_id: uuid.UUID,
    value: str,
    *,
    name: str,
    sealed: bool = False,
    identifier: uuid.UUID | None = None,
) -> uuid.UUID:
    """The key for a normalized `value`, created when it does not exist yet."""
    session.execute(
        text(
            "INSERT INTO access_keys(id, tenant_id, project_id, dimension_id, value, name, sealed) "
            "SELECT :identifier, tenant_id, id, :dimension, :value, :name, :sealed "
            "FROM projects WHERE id = :project "
            "ON CONFLICT (dimension_id, value) DO NOTHING"
        ),
        {
            "identifier": identifier or uuid.uuid4(),
            "dimension": dimension_id,
            "value": value,
            "name": name.strip() or value,
            "project": project_id,
            "sealed": sealed,
        },
    )
    return session.execute(
        text("SELECT id FROM access_keys WHERE dimension_id = :dimension AND value = :value"),
        {"dimension": dimension_id, "value": value},
    ).scalar_one()


def rename_key(
    session: Session,
    project_id: uuid.UUID,
    dimension_id: uuid.UUID,
    key_id: uuid.UUID,
    *,
    name: str,
) -> Key:
    _require_key(session, project_id, dimension_id, key_id)
    session.execute(
        text("UPDATE access_keys SET name = :name, updated_at = now() WHERE id = :id"),
        {"name": _clean(name, "name"), "id": key_id},
    )
    return _require_key(session, project_id, dimension_id, key_id)


def delete_key(
    session: Session, project_id: uuid.UUID, dimension_id: uuid.UUID, key_id: uuid.UUID
) -> None:
    _require_key(session, project_id, dimension_id, key_id)
    _delete(session, "DELETE FROM access_keys WHERE id = :id", key_id)


def _require_key(
    session: Session, project_id: uuid.UUID, dimension_id: uuid.UUID, key_id: uuid.UUID
) -> Key:
    row = session.execute(
        text(
            "SELECT k.id, k.dimension_id, k.value, k.name, k.sealed FROM access_keys k "
            "WHERE k.id = :id AND k.dimension_id = :dimension AND "
            f"{key_in_project('k.id', ':project')}"
        ),
        {"id": key_id, "dimension": dimension_id, "project": project_id},
    ).one_or_none()
    if row is None:
        raise VocabularyNotFound("key not found")
    return Key(*row)


def _delete(session: Session, statement: str, identifier: uuid.UUID) -> None:
    try:
        with session.begin_nested():
            session.execute(text(statement), {"id": identifier})
    except IntegrityError as exc:
        raise VocabularyInUse(
            "It is still used by a rule, a grant or a record's access. Remove those first."
        ) from exc
