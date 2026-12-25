"""The profile layers as a pure function of ledger rows.

``EntityProfile.user_overrides`` and ``EntityProfile.action_writeback`` are the
read-model copy of these folds. Writers record the ledger row first and keep
the copy equal to the fold, and the rebuild comparator proves they still are.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from backend.modules.ontology.entity_ledger.kinds import (
    FIELD_KEY_PREFIX,
    HUMAN_EDIT,
    OPERATION,
    OVERRIDE_FIELDS,
    PATCH_META_FIELDS,
    PROPERTY_KEY_PREFIX,
    SCOPE_ACTION,
    SCOPE_PROFILE,
)


@dataclass(frozen=True)
class LedgerRow:
    """The columns of one ledger row that a fold reads."""

    source_asset_kind: str
    write_scope: str | None
    contribution_key: str
    payload: Mapping[str, Any]


def override_entries(patch: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """The ledger entries (``contribution_key`` -> payload) one profile patch records.

    Every entry carries the patch's actor and time, which is what the profile
    stores once per patch as ``updated_by`` and ``updated_at``.
    """

    meta: dict[str, Any] = {}
    if "updated_by" in patch:
        meta["actor_id"] = patch["updated_by"]
    if "updated_at" in patch:
        meta["at"] = patch["updated_at"]
    entries: dict[str, dict[str, Any]] = {}
    for key, value in patch.items():
        if key in PATCH_META_FIELDS:
            continue
        if key == "properties":
            for name, property_value in dict(value or {}).items():
                entries[f"{PROPERTY_KEY_PREFIX}{name}"] = {"value": property_value, **meta}
        elif key in OVERRIDE_FIELDS:
            entries[key] = {"value": value, **meta}
        else:
            entries[f"{FIELD_KEY_PREFIX}{key}"] = {"value": value, **meta}
    return entries


def action_entries(
    properties: Mapping[str, Any], provenance: Mapping[str, Mapping[str, Any]]
) -> dict[str, dict[str, Any]]:
    """The ledger entries one action write records: the value and how it was written."""

    return {name: {**dict(provenance[name]), "value": value} for name, value in properties.items()}


def fold_user_overrides(rows: Iterable[LedgerRow]) -> dict[str, Any]:
    """``user_overrides`` as the human-edit rows say it is."""

    overrides: dict[str, Any] = {}
    properties: dict[str, Any] = {}
    latest: tuple[str, str] | None = None
    latest_meta: Mapping[str, Any] = {}
    for row in rows:
        if row.source_asset_kind != HUMAN_EDIT or row.write_scope != SCOPE_PROFILE:
            continue
        key = row.contribution_key
        if key.startswith(PROPERTY_KEY_PREFIX):
            properties[key[len(PROPERTY_KEY_PREFIX) :]] = row.payload.get("value")
        elif key.startswith(FIELD_KEY_PREFIX):
            overrides[key[len(FIELD_KEY_PREFIX) :]] = row.payload.get("value")
        else:
            overrides[key] = row.payload.get("value")
        stamp = (str(row.payload.get("at") or ""), key)
        if latest is None or stamp > latest:
            latest, latest_meta = stamp, row.payload
    if properties:
        overrides["properties"] = properties
    if "actor_id" in latest_meta:
        overrides["updated_by"] = latest_meta["actor_id"]
    if "at" in latest_meta:
        overrides["updated_at"] = latest_meta["at"]
    return overrides


def fold_action_writeback(rows: Iterable[LedgerRow]) -> dict[str, Any]:
    """``action_writeback`` as the operation rows say it is."""

    properties: dict[str, Any] = {}
    provenance: dict[str, Any] = {}
    for row in rows:
        if row.source_asset_kind != OPERATION or row.write_scope != SCOPE_ACTION:
            continue
        payload = dict(row.payload)
        properties[row.contribution_key] = payload.pop("value", None)
        provenance[row.contribution_key] = payload
    if not properties:
        return {}
    return {"properties": properties, "provenance": provenance}


__all__ = [
    "LedgerRow",
    "action_entries",
    "fold_action_writeback",
    "fold_user_overrides",
    "override_entries",
]
