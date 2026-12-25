"""GDPR Article 20: right to data portability.

Gathers every row a user has touched across the schema into a
single machine-readable bundle. The bundle is returned as a
dict keyed by logical category (e.g. ``owned_projects``,
``audit_entries_as_actor``) with each value a list of
row-as-dict entries.

Design principles:

1. **Manifest-driven.** Every user-FK column in the schema maps
   to an :class:`ExportSpec` in ``user_export_manifest``. Adding a
   new user-owned entity means appending one entry — not touching
   the export code. The same manifest also drives the erasure flow.

2. **Safe per-table cap.** ``max_rows_per_table`` prevents a
   runaway (e.g. ten million ``search_queries`` for a power
   user) from OOM-ing the API. Capped entries surface a
   ``truncated: True`` flag so the operator can rerun with a
   higher cap or stream via a follow-up endpoint. The default
   (50 000) comfortably covers realistic per-user volume; the
   worst-case violation of GDPR's "no excessive delay"
   interpretation is an operator explicitly hitting the cap
   and needing a paginated export, which the follow-up
   addresses cleanly.

3. **Read-only.** Export never mutates. Every query is bounded
   by the user_id filter on the declared column.

4. **Serialization via ``model_dump(mode='json')``.** Produces
   UTC-ISO timestamps + UUID strings out of the box. Callers
   can ``json.dumps`` the bundle directly.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Any, Iterable, Optional

from sqlmodel import Session, select

from backend.modules.compliance.user_export_manifest import (
    EXPORT_MANIFEST,
    EraseStrategy,
    ExportSpec,
)

logger = logging.getLogger(__name__)


# Per-table export row cap. See module docstring.
DEFAULT_MAX_ROWS_PER_TABLE = 50_000


@dataclass(frozen=True)
class UserExportBundle:
    """The assembled portability bundle.

    ``sections`` maps each manifest label to a dict with:
      - ``rows``: list of per-row dicts (Pydantic ``model_dump(mode='json')``)
      - ``count``: int, rows returned (after cap)
      - ``truncated``: bool, True iff the cap was hit

    ``manifest_version`` is bumped when a spec is added/removed
    so the consumer can tell which schema they received.
    """

    user_id: uuid.UUID
    exported_at: str  # ISO-8601 UTC
    manifest_version: int
    sections: dict[str, dict[str, Any]]
    truncated_any: bool


# Bump this when the manifest changes shape meaningfully.
_MANIFEST_VERSION = 1


def _row_to_dict(row: Any, exclude: frozenset[str]) -> dict[str, Any]:
    """Serialize a SQLModel row to a JSON-safe dict.

    ``mode="json"`` converts datetimes to ISO strings, UUIDs to
    their hex form, and enums to their values — everything a
    consumer needs for direct JSON emission.

    ``exclude`` drops secret-bearing columns per the spec.
    Applied via ``exclude=`` on ``model_dump``.
    """
    # SQLModel subclasses BaseModel → model_dump works.
    if exclude:
        return row.model_dump(mode="json", exclude=exclude)
    return row.model_dump(mode="json")


def _query_section(
    session: Session,
    spec: ExportSpec,
    user_id: uuid.UUID,
    max_rows: int,
) -> dict[str, Any]:
    """Run one manifest entry. Returns the section dict for the
    bundle."""
    # Custom query overrides the default single-column filter
    # for specs like ``Message`` that are scoped indirectly.
    if spec.custom_query is not None:
        all_rows = list(spec.custom_query(session, user_id))
        # Apply truncation in Python — cheaper than plumbing
        # a limit through the custom-query signature for the
        # handful of specs that need this path.
        truncated = len(all_rows) > max_rows
        rows = all_rows[:max_rows] if truncated else all_rows
    else:
        column = getattr(spec.model, spec.column, None)
        if column is None:
            logger.warning(
                "export manifest entry references missing column %s.%s",
                spec.model.__name__,
                spec.column,
            )
            return {"rows": [], "count": 0, "truncated": False}
        # Over-fetch by one to detect truncation without a second
        # COUNT round-trip.
        stmt = select(spec.model).where(column == user_id).limit(max_rows + 1)
        rows = list(session.scalars(stmt).all())
        truncated = len(rows) > max_rows
        if truncated:
            rows = rows[:max_rows]
    return {
        "rows": [_row_to_dict(r, spec.exclude) for r in rows],
        "count": len(rows),
        "truncated": truncated,
    }


def build_user_export(
    session: Session,
    *,
    user_id: uuid.UUID,
    max_rows_per_table: int = DEFAULT_MAX_ROWS_PER_TABLE,
    manifest: Optional[Iterable[ExportSpec]] = None,
) -> UserExportBundle:
    """Assemble the full portability bundle for ``user_id``.

    The caller is responsible for verifying authorization (this
    helper has no opinion on who can run it). The admin endpoint
    in ``backend/api/admin_compliance/routes.py`` gates on
    ``require_admin``.

    ``manifest`` override is injected primarily for tests that
    want to exercise a narrow slice; production callers should
    use the default :data:`EXPORT_MANIFEST`.
    """
    from datetime import datetime, timezone

    used_manifest = tuple(manifest) if manifest is not None else EXPORT_MANIFEST
    sections: dict[str, dict[str, Any]] = {}
    truncated_any = False
    for spec in used_manifest:
        if spec.label in sections:
            # Duplicate label means a manifest bug — fail loud
            # rather than silently overwrite one of the halves.
            raise ValueError(f"duplicate export label {spec.label!r} in manifest")
        section = _query_section(session, spec, user_id, max_rows_per_table)
        if section["truncated"]:
            truncated_any = True
        sections[spec.label] = section
    return UserExportBundle(
        user_id=user_id,
        exported_at=datetime.now(timezone.utc).isoformat(),
        manifest_version=_MANIFEST_VERSION,
        sections=sections,
        truncated_any=truncated_any,
    )


__all__ = [
    "DEFAULT_MAX_ROWS_PER_TABLE",
    "EXPORT_MANIFEST",
    "EraseStrategy",
    "ExportSpec",
    "UserExportBundle",
    "build_user_export",
]
