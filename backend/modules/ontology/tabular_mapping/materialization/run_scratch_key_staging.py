"""Connection-local staging for run-scratch key-set writes."""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping

from sqlalchemy import text
from sqlmodel import Session


def stage_key_sets(
    session: Session,
    *,
    run_id: uuid.UUID,
    generation: uuid.UUID,
    entries_by_kind: Mapping[str, Mapping[str, bool]],
    allowed_kinds: frozenset[str],
) -> dict[str, set[str]]:
    """Insert one bounded key window and return newly inserted members."""

    unknown = set(entries_by_kind) - allowed_kinds
    if unknown:
        raise ValueError(f"unknown scratch key kinds {sorted(unknown)!r}")
    rows = [
        {"kind": kind, "key": key, "is_new": is_new}
        for kind, entries in entries_by_kind.items()
        for key, is_new in entries.items()
    ]
    if not rows:
        return {}
    inserted = session.execute(
        text(
            "INSERT INTO tabular_materialization_run_keys "
            "(run_id, generation, kind, key, is_new) "
            "SELECT :run_id, :generation, staged.kind, staged.key, staged.is_new "
            "FROM jsonb_to_recordset(CAST(:payload AS jsonb)) "
            "AS staged(kind text, key text, is_new boolean) "
            "ON CONFLICT DO NOTHING RETURNING kind, key"
        ),
        {
            "run_id": run_id,
            "generation": generation,
            "payload": json.dumps(rows, separators=(",", ":")),
        },
    ).all()
    by_kind: dict[str, set[str]] = {}
    for kind, key in inserted:
        by_kind.setdefault(kind, set()).add(key)
    return by_kind


__all__ = ["stage_key_sets"]
