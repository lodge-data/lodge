"""Asset reference labeling for report exports."""

from __future__ import annotations

import uuid
from collections import defaultdict
from typing import Any, Callable, Iterable, Optional

from sqlmodel import col, select

# Callers pass in a resolver so renderers stay DB-free. Resolver
# returns the human name for a (kind, id) ref, or ``None`` if the
# asset has since been deleted (we render "[deleted]" rather than
# leaking the raw UUID).
AssetLabelLookup = Callable[[str, str], Optional[str]]


def ref_line(ref: dict, lookup: AssetLabelLookup) -> str:
    kind = str(ref.get("kind", "?"))
    asset_id = str(ref.get("id", ""))
    name = lookup(kind, asset_id)
    if name is None:
        name = "[deleted]"
    prefix = ref.get("label")
    if prefix:
        return f"{prefix}: {kind} — {name}"
    return f"{kind} — {name}"


def build_asset_label_lookup(session, project_id, refs: Iterable[dict]) -> AssetLabelLookup:
    """Return a lookup that resolves (kind, id) -> display name.

    Prefetches names once, batched per kind, so a rendering pass is
    a dict lookup regardless of how many refs the report has. Refs
    that don't resolve (asset deleted between report save and
    export) come back as ``None``; the renderer writes
    "[deleted]". We don't raise — a deleted asset shouldn't block
    the export of a saved narrative.
    """
    from backend.modules.assets import AssetKind, get_kind, model_for

    by_kind: dict[str, set[uuid.UUID]] = defaultdict(set)
    for ref in refs:
        try:
            kind_value = str(ref.get("kind", ""))
            asset_id = uuid.UUID(str(ref.get("id", "")))
        except (ValueError, TypeError):
            continue
        # Skip kinds the registry doesn't know — older saved rows
        # may carry deprecated kind strings. The renderer will hit
        # the default "[deleted]" fallback.
        try:
            AssetKind(kind_value)
        except ValueError:
            continue
        by_kind[kind_value].add(asset_id)

    names: dict[tuple[str, str], str] = {}
    for kind_value, ids in by_kind.items():
        info = get_kind(kind_value)
        model: Any = model_for(kind_value)
        if not hasattr(model, info.name_column):
            continue
        name_col = getattr(model, info.name_column)
        stmt = (
            select(col(model.id), name_col)
            .where(col(model.id).in_(ids))
            .where(col(model.project_id) == project_id)
        )
        for row_id, row_name in session.execute(stmt).all():
            names[(kind_value, str(row_id))] = str(row_name) if row_name else ""

    def lookup(kind: str, asset_id: str) -> Optional[str]:
        return names.get((kind, asset_id))

    return lookup
