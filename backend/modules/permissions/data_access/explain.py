"""Explain whether a person sees a record, and which rule decided.

The answer is read from the same tables the database policies use, so it cannot
disagree with what the person actually gets: visibility comes from the person's
materialized tuple set, and the reasons come from the record's contributions
and the person's grants, each naming the rule that produced it.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.assets.types import AssetKind
from backend.modules.permissions.access_changes.model import requirement_from_tuple
from backend.modules.permissions.data_access.dimension_names import dimension_named_by
from backend.modules.permissions.data_access.field_visibility import (
    ProtectedField,
    protected_fields,
    visible_tuples,
)
from backend.modules.permissions.data_access.link_targets import live_record_sql
from backend.modules.permissions.data_access.record_keys import key_names
from backend.modules.permissions.data_access.record_source import describe, records_by_id, table_of
from backend.modules.permissions.data_access.tuples import AccessRequirements, PrincipalGrants
from backend.modules.permissions.data_access.work import WorkItem, rule_applying_sql

# Other features that write contributions (folders, lineage) register how to name
# their source here, so the explanation shows "Folder: Payroll" and not an id.
SourceLabel = Callable[[Session, uuid.UUID, uuid.UUID], str | None]
SOURCE_LABELS: dict[str, SourceLabel] = {}


def _rule_label(session: Session, project_id: uuid.UUID, source_id: uuid.UUID) -> str | None:
    return session.execute(
        text("SELECT name FROM access_rules WHERE id = :id AND project_id = :project"),
        {"id": source_id, "project": project_id},
    ).scalar()


SOURCE_LABELS["rule"] = _rule_label


def _label(session: Session, project_id: uuid.UUID, kind: str, source_id: uuid.UUID) -> str | None:
    if kind == "rule" and source_id == project_id:
        return "Waiting to be classified"
    label = SOURCE_LABELS.get(kind)
    return label(session, project_id, source_id) if label else None


def _names(session: Session, project_id: uuid.UUID) -> dict[uuid.UUID, str]:
    names: dict[uuid.UUID, str] = {
        identifier: name
        for identifier, name in session.execute(
            text(
                "SELECT id, name FROM access_dimensions WHERE "
                f"{dimension_named_by('id', ':project')}"
            ),
            {"project": project_id},
        ).all()
    }
    names.update(key_names(session, project_id))
    return names


def _grants(session: Session, project_id: uuid.UUID, kind: str, principal: str) -> list[dict]:
    rows = session.execute(
        text(
            "SELECT key_id, dimension_id, source_kind, source_id FROM access_principal_grants "
            "WHERE project_id = :project AND principal_kind = :kind AND principal_id = :id"
        ),
        {"project": project_id, "kind": kind, "id": principal},
    )
    return [
        {"key": key, "dimension": dimension, "source_kind": source, "source_id": source_id}
        for key, dimension, source, source_id in rows
    ]


def explain_access(
    session: Session,
    project_id: uuid.UUID,
    principal_kind: str,
    principal_id: str,
    asset_kind: AssetKind,
    record: uuid.UUID,
) -> dict[str, Any]:
    table = table_of(asset_kind)
    row = session.execute(
        text(
            f"SELECT access_tuple_id, own_access_tuple_id FROM {table} "
            "WHERE id = :id AND project_id = :project"
        ),
        {"id": record, "project": project_id},
    ).one_or_none()
    if row is None:
        return {"decision": "missing"}
    effective, own = row
    records = records_by_id(session, project_id, asset_kind, [record])
    names = _names(session, project_id)
    grants = _grants(session, project_id, principal_kind, principal_id)
    keys = frozenset(g["key"] for g in grants if g["key"])
    held = PrincipalGrants(keys, frozenset(g["dimension"] for g in grants if g["dimension"]), keys)
    fields = protected_fields(session, project_id, asset_kind.value, [str(record)]).get(
        str(record), []
    )
    asked = {tuple_id for item in fields for tuple_id in item.tuple_ids}
    if effective is not None:
        asked.add(effective)
    seen = visible_tuples(session, project_id, principal_kind, principal_id, asked)
    visible = effective is None or effective in seen
    pending = session.execute(
        text(
            "SELECT EXISTS (SELECT 1 FROM access_rules r WHERE r.project_id = :project "
            f"AND r.enabled AND r.kind = 'classification' AND {rule_applying_sql('r')} "
            "AND (NOT r.definition ? 'operations' OR (r.definition->'operations') ? 'read')) OR "
            "EXISTS (SELECT 1 FROM lodge_private.access_record_holds h WHERE h.project_id=:project "
            "AND 'read'=ANY(h.operations) AND h.target_kind=:kind "
            "AND h.target_id=coalesce((SELECT logical_asset_id FROM "
            "lodge_private.asset_access_instances WHERE project_id=:project AND asset_kind=:kind "
            "AND asset_id=:id),:id))"
        ),
        {"project": project_id, "kind": asset_kind.value, "id": record},
    ).scalar_one()
    visible = visible and not pending
    contributions = session.execute(
        text(
            "SELECT c.source_kind, c.source_id, t.scope_requirements, t.markings "
            "FROM access_requirement_contributions c JOIN access_tuples t ON t.id = c.tuple_id "
            "WHERE c.project_id = :project AND c.target_kind = :kind "
            "AND c.target_id = coalesce((SELECT logical_asset_id FROM "
            "lodge_private.asset_access_instances "
            "WHERE project_id = :project AND asset_kind = :kind AND asset_id = :id), :id) "
            "AND c.property_name IS NULL ORDER BY c.source_kind, c.created_at"
        ),
        {"project": project_id, "kind": asset_kind.value, "id": record},
    ).all()
    explained = []
    for source_kind, source_id, scopes, markings in contributions:
        requirement = requirement_from_tuple(scopes, list(markings or []))
        explained.append(
            {
                "source_kind": source_kind,
                "source_id": str(source_id),
                "source": _label(session, project_id, source_kind, source_id),
                "allows": held.permits(requirement),
                "clauses": _clauses(requirement, grants, names),
            }
        )
    return {
        "decision": "visible" if visible else "hidden",
        "properties": _field_answers(session, project_id, fields, seen, visible),
        "record": describe(records[0]) if records else {"id": str(record)},
        "open": effective is None,
        "classification_pending": pending,
        "inherited": effective is not None and effective != own and not contributions,
        "contributions": explained,
        "blocked_by": [
            item["source"] or item["source_kind"] for item in explained if not item["allows"]
        ],
        "held": [
            {
                "key": names.get(g["key"] or g["dimension"], "unknown"),
                "whole_dimension": g["dimension"] is not None,
                "source_kind": g["source_kind"],
                "source": _label(session, project_id, "rule", g["source_id"]) or g["source_kind"],
            }
            for g in grants
        ],
    }


def _field_answers(
    session: Session,
    project_id: uuid.UUID,
    fields: list[ProtectedField],
    seen: set[uuid.UUID],
    record_visible: bool,
) -> list[dict[str, Any]]:
    """Each protected field of the record: whether the person sees it, and which rules guard it."""
    labels: dict[tuple[str, uuid.UUID], str] = {}
    for kind, source_id in {source for item in fields for source in item.sources}:
        labels[(kind, source_id)] = _label(session, project_id, kind, source_id) or kind
    return [
        {
            "name": item.name,
            "visible": record_visible and item.readable_through(seen),
            "rules": sorted(labels[source] for source in item.sources),
        }
        for item in fields
    ]


def _clauses(requirement: AccessRequirements, grants: list[dict], names: dict) -> list[dict]:
    clauses = []
    for scope in sorted(requirement.scopes, key=lambda s: str(s.dimension_id)):
        via = [
            g
            for g in grants
            if g["dimension"] == scope.dimension_id or (g["key"] in scope.acceptable_keys)
        ]
        clauses.append(
            {
                "type": "scope",
                "dimension": names.get(scope.dimension_id, "unknown"),
                "any_of": sorted(names.get(key, "unknown") for key in scope.acceptable_keys),
                "satisfied": bool(scope.acceptable_keys) and bool(via),
                "empty": not scope.acceptable_keys,
            }
        )
    for marking in sorted(requirement.markings, key=str):
        clauses.append(
            {
                "type": "marking",
                "marking": names.get(marking, "unknown"),
                "satisfied": any(g["key"] == marking for g in grants),
            }
        )
    return clauses


def check_access(session: Session, item: WorkItem) -> dict[str, Any]:
    assert item.project_id is not None
    payload = item.payload
    if payload.get("record_id") is None:
        return _search(session, item.project_id, payload)
    return explain_access(
        session,
        item.project_id,
        payload["principal_kind"],
        payload["principal_id"],
        AssetKind(payload["asset_kind"]),
        uuid.UUID(payload["record_id"]),
    )


def _search(session: Session, project_id: uuid.UUID, payload: dict[str, Any]) -> dict[str, Any]:
    """Records whose name matches the query, a page at a time, for the caller to pick."""

    from backend.modules.assets.registry import get_kind

    module = get_kind(AssetKind(payload["asset_kind"]))
    column = module.name_column
    link_target = bool(payload.get("link_target"))
    # Linking a person picks among live records Main owns, labelled with their type.
    extra_column, extra_filter = (
        (",t.entity_type AS type", f" AND {live_record_sql('t')}") if link_target else ("", "")
    )
    rows = (
        session.execute(
            text(
                f"SELECT t.id,t.{column} AS name{extra_column},count(*) OVER() AS total "
                f"FROM {module.table_name} t WHERE t.project_id=:project "
                f"AND t.{column} ILIKE :query{extra_filter} "
                f"ORDER BY t.{column},t.id LIMIT 50 OFFSET :offset"
            ),
            {
                "project": project_id,
                "query": f"%{payload['query']}%",
                "offset": payload.get("offset", 0),
            },
        )
        .mappings()
        .all()
    )
    return {
        "decision": "choose",
        "matches": [
            {"id": str(r["id"]), "name": r["name"], **({"type": r["type"]} if "type" in r else {})}
            for r in rows
        ],
        "total": rows[0]["total"] if rows else 0,
        "offset": payload.get("offset", 0),
    }
