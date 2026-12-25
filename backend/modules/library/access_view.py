"""Who can see an item and why: requirements, their sources, and a per-person check."""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import BaseModel
from sqlalchemy import text
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.modules.library.authorization import authorize_call
from backend.modules.permissions.data_access.record_keys import record_keys

_SOURCE_LABELS = {
    "rule": "An access rule",
    "direct": "Set on this item",
    "lineage": "Inherited from a source it was built from",
    "relationship": "Inherited from a linked record",
}


class NamedKey(BaseModel):
    id: uuid.UUID
    name: str


class ScopeClause(BaseModel):
    dimension_id: uuid.UUID
    dimension_name: str
    keys: list[NamedKey]


class AccessSource(BaseModel):
    kind: str
    label: str
    folder_id: uuid.UUID | None = None
    source_id: uuid.UUID | None = None
    scopes: list[ScopeClause]
    markings: list[NamedKey]


class ItemAccess(BaseModel):
    open: bool
    scopes: list[ScopeClause]
    markings: list[NamedKey]
    sources: list[AccessSource]


class AccessCheck(BaseModel):
    allowed: bool
    missing_scopes: list[ScopeClause]
    missing_markings: list[NamedKey]


class Vocabulary(BaseModel):
    dimensions: list[dict[str, Any]]


def _ids(scopes: list[dict], markings: list[str]) -> list[uuid.UUID]:
    found = [uuid.UUID(m) for m in markings]
    for clause in scopes:
        found.append(uuid.UUID(clause["dimension_id"]))
        found.extend(uuid.UUID(k) for k in clause["acceptable_keys"])
    return found


def _clauses(scopes: list[dict], names: dict[str, Any]) -> list[ScopeClause]:
    return [
        ScopeClause(
            dimension_id=uuid.UUID(clause["dimension_id"]),
            dimension_name=names.get(clause["dimension_id"], {}).get("name", "A group"),
            keys=[
                NamedKey(id=uuid.UUID(k), name=names.get(k, {}).get("name", "A value"))
                for k in clause["acceptable_keys"]
            ],
        )
        for clause in scopes
    ]


def _markings(markings: list[str], names: dict[str, Any]) -> list[NamedKey]:
    return [
        NamedKey(id=uuid.UUID(m), name=names.get(m, {}).get("name", "A marking")) for m in markings
    ]


def _folder_sources(chain: list[dict], names: dict[str, Any]) -> list[AccessSource]:
    """Attribute each requirement to the folder that decides it.

    Markings accumulate, so every marking is credited to the nearest folder that
    sets it. A scope dimension is decided by the nearest folder naming it, so a
    farther folder's clause on the same dimension is not shown.
    """
    sources: list[AccessSource] = []
    seen_dimensions: set[str] = set()
    seen_markings: set[str] = set()
    for folder in chain:
        scopes = [c for c in folder["scopes"] if c["dimension_id"] not in seen_dimensions]
        markings = [m for m in folder["markings"] if m not in seen_markings]
        seen_dimensions.update(c["dimension_id"] for c in scopes)
        seen_markings.update(markings)
        if scopes or markings:
            sources.append(
                AccessSource(
                    kind="folder",
                    label=f"Inherited from the {folder['name']} folder",
                    folder_id=uuid.UUID(folder["folder_id"]),
                    scopes=_clauses(scopes, names),
                    markings=_markings(markings, names),
                )
            )
    return sources


def item_access(
    session: Session,
    project_id: uuid.UUID,
    item_type: str,
    item_id: uuid.UUID,
    *,
    principal: tuple[str, str] | None = None,
    actor: AuthUser | None = None,
) -> tuple[ItemAccess, AccessCheck | None]:
    params = {
        "project": project_id,
        "kind": item_type,
        "id": item_id,
        "pkind": principal[0] if principal else None,
        "pid": principal[1] if principal else None,
    }
    authorize_call(session, actor, "item_access", params)
    raw = session.execute(
        text("SELECT lodge_library_item_access(:project, :kind, :id, :pkind, :pid)"),
        {
            "project": project_id,
            "kind": item_type,
            "id": item_id,
            "pkind": principal[0] if principal else None,
            "pid": principal[1] if principal else None,
        },
    ).scalar_one()
    wanted = _ids(raw["scopes"], raw["markings"])
    for source in raw["sources"]:
        wanted += _ids(source["scopes"], source["markings"])
    for folder in raw["folders"]:
        wanted += _ids(folder["scopes"], folder["markings"])
    if raw["check"]:
        wanted += _ids(raw["check"]["missing_scopes"], raw["check"]["missing_markings"])
    if wanted:
        authorize_call(
            session,
            actor,
            "access_names",
            {"project": project_id, "ids": list(dict.fromkeys(wanted))},
        )
    names = (
        session.execute(
            text("SELECT lodge_library_access_names(:project, CAST(:ids AS uuid[]))"),
            {"project": project_id, "ids": list(dict.fromkeys(wanted))},
        ).scalar_one()
        if wanted
        else {}
    )
    sources = _folder_sources(raw["folders"], names)
    for source in raw["sources"]:
        if source["source_kind"] == "folder":
            continue
        sources.append(
            AccessSource(
                kind=source["source_kind"],
                label=_SOURCE_LABELS.get(source["source_kind"], "Another source"),
                source_id=uuid.UUID(source["source_id"]),
                scopes=_clauses(source["scopes"], names),
                markings=_markings(source["markings"], names),
            )
        )
    access = ItemAccess(
        open=not raw["scopes"] and not raw["markings"],
        scopes=_clauses(raw["scopes"], names),
        markings=_markings(raw["markings"], names),
        sources=sources,
    )
    check = None
    if raw["check"]:
        check = AccessCheck(
            allowed=raw["check"]["allowed"],
            missing_scopes=_clauses(raw["check"]["missing_scopes"], names),
            missing_markings=_markings(raw["check"]["missing_markings"], names),
        )
    return access, check


def vocabulary(
    session: Session, project_id: uuid.UUID, *, actor: AuthUser | None = None
) -> Vocabulary:
    authorize_call(session, actor, "access_vocabulary", {"project": project_id})
    dimensions = session.execute(
        text("SELECT lodge_library_access_vocabulary(:project)"), {"project": project_id}
    ).scalar_one()
    keys = [(uuid.UUID(key["id"]), key) for dimension in dimensions for key in dimension["keys"]]
    labels = record_keys(
        session, project_id, ((key_id, key["value"], key["name"]) for key_id, key in keys)
    )
    for key_id, key in keys:
        if key_id in labels:
            key["name"] = labels[key_id].label
    for dimension in dimensions:
        dimension["keys"].sort(key=lambda key: (key["name"].casefold(), key["id"]))
    return Vocabulary(dimensions=dimensions)
