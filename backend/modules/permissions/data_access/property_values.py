"""Classify protected values and rejoin only values the current principal can read."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements

# The protected copy of a record's summary: a whole-record field, not a property.
_CONTEXT_SUMMARY = "__lodge_context_summary__"


def set_rule_properties(
    session: Session,
    project_id: uuid.UUID,
    kind: AssetKind,
    target_id: uuid.UUID,
    rule_id: uuid.UUID,
    properties: Mapping[str, AccessRequirements],
) -> None:
    """Replace one rule's property requirements without withdrawing another rule."""
    if kind not in (AssetKind.ENTITY, AssetKind.RELATIONSHIP, AssetKind.DATATABLE):
        return
    logical_id = session.execute(
        text("SELECT lodge_private.logical_access_target(:project, :kind, :id)"),
        {"project": project_id, "kind": kind.value, "id": target_id},
    ).scalar_one()
    params = {"project": project_id, "kind": kind.value, "id": logical_id, "rule": rule_id}
    session.execute(
        text(
            "DELETE FROM lodge_private.property_rule_contributions WHERE project_id = :project "
            "AND target_kind = :kind AND target_id = :id AND rule_id = :rule"
        ),
        params,
    )
    for name, requirements in properties.items():
        tuple_id = intern_requirements(session, project_id, requirements)
        if tuple_id is None:
            continue
        session.execute(
            text(
                "INSERT INTO lodge_private.property_rule_contributions "
                "(project_id, target_kind, target_id, property_name, rule_id, "
                "tuple_id,original_property_names) "
                "VALUES (:project, :kind, :id, "
                "CASE WHEN :kind='datatable' THEN pg_catalog.lower(:name) ELSE :name END,"
                ":rule, :tuple,CASE WHEN :kind='datatable' THEN ARRAY[CAST(:name AS text)] END) "
                "ON CONFLICT(project_id,target_kind,target_id,property_name,rule_id) "
                "DO UPDATE SET tuple_id=public.lodge_combine_access_tuples(EXCLUDED.project_id,"
                "ARRAY[property_rule_contributions.tuple_id,EXCLUDED.tuple_id]),"
                "original_property_names=lodge_private.merge_column_originals(jsonb_build_array("
                "to_jsonb(property_rule_contributions.original_property_names),"
                "to_jsonb(EXCLUDED.original_property_names)))"
            ),
            {
                **params,
                "name": name,
                "tuple": tuple_id,
            },
        )
    session.execute(
        text("SELECT lodge_private.refresh_property_projection(:project, :kind, :id)"), params
    )


def withdraw_rule_properties(session: Session, project_id: uuid.UUID, rule_id: uuid.UUID) -> int:
    rows = session.execute(
        text(
            "DELETE FROM lodge_private.property_rule_contributions WHERE project_id = :project "
            "AND rule_id = :rule RETURNING target_kind, target_id"
        ),
        {"project": project_id, "rule": rule_id},
    ).all()
    for kind, target_id in sorted(set(rows)):
        session.execute(
            text("SELECT lodge_private.refresh_property_projection(:project, :kind, :id)"),
            {"project": project_id, "kind": kind, "id": target_id},
        )
    return len(set(rows))


def readable_values(
    session: Session,
    kind: AssetKind,
    ids: Sequence[uuid.UUID],
    *,
    names: Sequence[str] | None = None,
    merged_members: bool = True,
    foldable_members: Mapping[uuid.UUID, list[uuid.UUID]] | None = None,
) -> dict[uuid.UUID, dict[str, Any]]:
    """One policy-filtered query for the whole response page.

    ``names`` limits the read to those properties; None reads every one.
    ``merged_members`` fills an entity's gaps from the entities merged into it.
    """
    column = "entity_id" if kind == AssetKind.ENTITY else "relationship_id"
    only = "" if names is None else " AND property_name = ANY(:names)"
    rows = session.execute(
        text(
            f"SELECT {column}, property_name, value FROM entity_restricted_properties "
            f"WHERE {column} = ANY(:ids){only}"
        ),
        {"ids": list(ids), "names": list(names or ())},
    )
    result: dict[uuid.UUID, dict[str, Any]] = {}
    for target_id, name, value in rows:
        result.setdefault(target_id, {})[name] = value
    if merged_members and kind == AssetKind.ENTITY and ids:
        _fill_from_merged_members(session, ids, result, names, foldable_members=foldable_members)
    return result


def own_protected_values(
    session: Session, kind: AssetKind, ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, dict[str, Any]]:
    """Each record's own protected values the session may read, merged members excluded.

    Derived indexes rebuild from the record's public JSON, which never holds a
    protected value. They add these so a reader cleared for a field keeps it;
    a value the session may not read is also a row it cannot see or delete.
    """
    if not ids:
        return {}
    return {
        target_id: {name: value for name, value in values.items() if name != _CONTEXT_SUMMARY}
        for target_id, values in readable_values(session, kind, ids, merged_members=False).items()
    }


def clear_protected_values(
    session: Session, kind: AssetKind, target_id: uuid.UUID, names: Sequence[str]
) -> int:
    """Remove the named protected values of one record.

    A writer that drops a key from the record's public JSON cannot remove a
    protected value that way, because the JSON never held it. The caller must
    be able to read each value it removes, as writing one requires; otherwise
    the database refuses the whole call (SQLSTATE 42501).
    """
    if not names:
        return 0
    return int(
        session.execute(
            text("SELECT public.lodge_clear_protected_values(:kind, :id, CAST(:names AS text[]))"),
            {"kind": kind.value, "id": target_id, "names": list(names)},
        ).scalar_one()
    )


def _fill_from_merged_members(
    session: Session,
    ids: Sequence[uuid.UUID],
    result: dict[uuid.UUID, dict[str, Any]],
    names: Sequence[str] | None = None,
    *,
    foldable_members: Mapping[uuid.UUID, list[uuid.UUID]] | None = None,
) -> None:
    """Gap-fill each survivor's protected values from the entities merged into it.

    A merge leaves every protected value on the entity that carried it. A
    survivor shows a member's value only when the member has no record
    requirement or the survivor's exact one (the rule activation's fold
    follows), and each value still passes the policy on its own row. The
    survivor's own value wins; members fill gaps in id order.
    """
    from backend.modules.ontology.entity_survivors import foldable_members_of

    member_ids_by_survivor = (
        foldable_members
        if foldable_members is not None
        else foldable_members_of(session, canonical_ids=ids)
    )
    all_members = [member for members in member_ids_by_survivor.values() for member in members]
    if not all_members:
        return
    member_values: dict[uuid.UUID, dict[str, Any]] = {}
    for member_id, name, value in session.execute(
        text(
            "SELECT entity_id, property_name, value FROM entity_restricted_properties "
            "WHERE entity_id = ANY(:ids) AND property_name <> '__lodge_context_summary__'"
            + ("" if names is None else " AND property_name = ANY(:names)")
        ),
        {"ids": all_members, "names": list(names or ())},
    ):
        member_values.setdefault(member_id, {})[name] = value
    for survivor_id, members in member_ids_by_survivor.items():
        for member_id in members:
            filled = result.setdefault(survivor_id, {})
            for name, value in member_values.get(member_id, {}).items():
                filled.setdefault(name, value)


def attach_readable_values(
    session: Session,
    kind: AssetKind,
    rows: Sequence[dict[str, Any]],
    *,
    fields: Sequence[str] = (),
    foldable_members: Mapping[uuid.UUID, list[uuid.UUID]] | None = None,
) -> None:
    """Restore approved values after rendering public fields and profile overlays."""
    ids = [uuid.UUID(str(row["id"])) for row in rows if "policy" not in row]
    requested_names = [*fields, _CONTEXT_SUMMARY] if fields else None
    values = (
        readable_values(
            session,
            kind,
            ids,
            names=requested_names,
            foldable_members=foldable_members,
        )
        if ids
        else {}
    )
    for row in rows:
        if "policy" in row:
            continue
        private = values.get(uuid.UUID(str(row["id"])), {})
        summary = private.pop(_CONTEXT_SUMMARY, None)
        if summary is not None:
            row["context_summary"] = summary
        row["properties"] = {
            **(row.get("properties") or {}),
            **{key: value for key, value in private.items() if not fields or key in fields},
        }
