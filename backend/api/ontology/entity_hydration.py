"""Turn visible entity rows into response rows, one way for every list surface.

The positional list, the keyset page and the batch lookup all select ids
through the visibility query and then hand the rows here, so protected values,
operation refusals, avatars, profiles and the projected ``fields`` view render
identically no matter which route served them. Row-level security on the
caller's governed session decides which records and protected values exist
for them; the operation (and ``embed`` for a public read) removes the fields
and records it may not disclose.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal, Sequence

from fastapi import HTTPException
from sqlalchemy import text
from sqlmodel import Session

from backend.api.ontology.entity_profile_attach import (
    _attach_existing_profile,
    _existing_profiles_by_entity_id,
    _overridden_display_names,
)
from backend.models.knowledge.entities import Entity
from backend.modules.assets.avatar_bindings import add_bound_avatars
from backend.modules.assets.avatars import load_avatar_map
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.entity_ordering import parse_entity_order
from backend.modules.ontology.entity_survivors import foldable_members_of
from backend.modules.ontology.entity_visibility import entities_by_id, entity_visibility
from backend.modules.ontology.read_model_entities import (
    active_entity_aggregates,
    apply_active_entity_aggregate,
)
from backend.modules.ontology.read_model_entity_summaries import (
    ActiveEntitySummary,
    entity_projections_by_id,
    entity_summaries_by_id,
)
from backend.modules.ontology.record_rendering import admit_rendered, entity_fields
from backend.modules.ontology.timeseries import (
    TIMESERIES_ERROR_STATUS,
    TimeSeriesReadError,
    read_entities_timeseries_snapshot,
    visible_snapshot_values,
)
from backend.modules.permissions.data_access.record_admission import (
    operation_denials,
    required_operations,
)
from backend.modules.permissions.data_access.rules import AccessOperation

EntityView = Literal["full", "summary"]
MAX_FIELDS = 64


def _apply_overridden_names(session: Session, rows: list[dict[str, Any]]) -> None:
    """Give profile-less rows the display name a person set (see
    ``_overridden_display_names``)."""

    ids = [row["id"] for row in rows if row.get("id") is not None]
    if not ids:
        return
    names = _overridden_display_names(session, ids)
    for row in rows:
        row_id = row.get("id")
        name = names.get(row_id) if isinstance(row_id, uuid.UUID) else None
        if name is not None:
            row["canonical_name"] = name


def _record_timestamps(
    session: Session,
    entity_ids: Sequence[uuid.UUID],
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> dict[uuid.UUID, tuple[datetime, datetime]]:
    """Created and updated times for ids the caller's page already admitted.

    Summary and projected rows carry only identity columns (summaries must not
    grow beyond them), so their timestamps are read here by primary key.
    """
    if not entity_ids:
        return {}
    rows = session.execute(
        text(
            """
            SELECT id, created_at, updated_at
            FROM entities
            WHERE id = ANY(CAST(:entity_ids AS uuid[]))
              AND project_id = :project_id
              AND tenant_id IS NOT DISTINCT FROM CAST(:tenant_id AS uuid)
            """
        ),
        {"entity_ids": list(entity_ids), "project_id": project_id, "tenant_id": tenant_id},
    ).mappings()
    return {row["id"]: (row["created_at"], row["updated_at"]) for row in rows}


def entity_summary_row(rendered: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": rendered.get("id"),
        "entity_type": rendered.get("entity_type"),
        "canonical_name": rendered.get("canonical_name"),
        "mention_count": rendered.get("mention_count", 0),
    }


def visible_entity_ids(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_ids: Sequence[uuid.UUID],
    include_all: bool,
    operation: AccessOperation = "read",
) -> list[uuid.UUID]:
    """The requested entity ids this caller may see for ``operation``, in request order.

    Row-level security hides unreadable ids; the visibility query also drops
    ids ``operation`` refuses as a whole.
    """

    unique = list(dict.fromkeys(entity_ids))
    if not unique:
        return []
    visibility = entity_visibility(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_ids=unique,
        world_only=not include_all,
        operation=operation,
    )
    visible = {
        row.entity_id
        for row in visibility.page(
            order=parse_entity_order(None, definitions_by_name={}), limit=len(unique)
        )
    }
    return [entity_id for entity_id in unique if entity_id in visible]


def visible_entities(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_ids: Sequence[uuid.UUID],
    include_all: bool,
    operation: AccessOperation = "read",
) -> list[Entity]:
    """The requested entities this caller may see for ``operation``, in request order."""

    return entities_by_id(
        session,
        visible_entity_ids(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            entity_ids=entity_ids,
            include_all=include_all,
            operation=operation,
        ),
    )


def hydrate_entity_rows(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_ids: Sequence[uuid.UUID],
    view: EntityView,
    fields: Sequence[str],
    operation: AccessOperation = "read",
    snapshot_as_of: datetime | None = None,
    snapshot_fields: Sequence[str] | None = None,
    preloaded_summaries: Sequence[ActiveEntitySummary] | None = None,
    preloaded_projections: Sequence[ActiveEntitySummary] | None = None,
    include_avatars: bool = True,
) -> list[dict[str, Any]]:
    """Render visible entity ids as response rows.

    ``summary`` loads only identity columns. ``fields`` projects the full
    view down to the named properties and skips profile and aggregate
    loading, which is the payload an app wants when it reads thousands of
    rows. The unprojected full view keeps the profile overlay the entity
    browser renders.

    ``entity_ids`` were selected by a governed visibility read. Records
    ``operation`` refuses as a whole (``embed`` under a public read) are
    dropped; fields it refuses are removed from every view that carries
    properties.
    """

    refused = (
        operation_denials(session, project_id, AssetKind.ENTITY, entity_ids, operation)
        if required_operations(operation)
        else {}
    )
    ids = [entity_id for entity_id in entity_ids if "" not in refused.get(entity_id, ())]
    if preloaded_summaries is not None and view != "summary":
        raise ValueError("Preloaded entity summaries require view=summary")
    if preloaded_projections is not None and (view != "full" or not fields):
        raise ValueError("Preloaded entity projections require a projected full view")
    if preloaded_summaries is not None and preloaded_projections is not None:
        raise ValueError("Only one preloaded entity representation may be supplied")
    preloaded = (
        preloaded_summaries
        if preloaded_summaries is not None
        else preloaded_projections
        if preloaded_projections is not None
        else ()
    )
    preloaded_by_id = {entity.id: entity for entity in preloaded}
    entities: list[Any] = (
        [preloaded_by_id[entity_id] for entity_id in ids if entity_id in preloaded_by_id]
        if preloaded_summaries is not None or preloaded_projections is not None
        else entity_summaries_by_id(session, ids, project_id=project_id, tenant_id=tenant_id)
        if view == "summary"
        else entity_projections_by_id(
            session,
            ids,
            project_id=project_id,
            tenant_id=tenant_id,
            fields=fields,
            defer_protected_values=True,
        )
        if fields
        else entities_by_id(session, ids)
    )
    loaded_ids = [entity.id for entity in entities]
    # Both avatar borrowing and protected-value gap-filling need the page's
    # merged members; resolve once for the batch instead of twice per page.
    foldable_members = (
        foldable_members_of(session, canonical_ids=loaded_ids)
        if loaded_ids and (include_avatars or view != "summary")
        else {}
    )
    avatar_map = (
        load_avatar_map(
            session,
            [("entity", entity.id) for entity in entities],
            tenant_id=tenant_id,
            foldable_members=foldable_members,
        )
        if include_avatars
        else {}
    )
    if include_avatars:
        avatar_map = add_bound_avatars(
            session,
            project_id,
            avatar_map,
            type_by_entity={entity.id: entity.entity_type for entity in entities},
        )
    if view == "summary":
        rows = [
            {
                **entity_summary_row(
                    {
                        "id": entity.id,
                        "entity_type": entity.entity_type,
                        "canonical_name": entity.canonical_name,
                        "mention_count": entity.mention_count,
                    }
                ),
                "created_at": getattr(entity, "created_at", None),
                "updated_at": getattr(entity, "updated_at", None),
            }
            for entity in entities
        ]
        _apply_overridden_names(session, rows)
    else:
        rendered_entities = [
            {
                **entity_fields(entity),
                "created_at": getattr(entity, "created_at", None),
                "updated_at": getattr(entity, "updated_at", None),
            }
            for entity in entities
        ]
        if fields:
            rows = []
            for rendered in rendered_entities:
                row = entity_summary_row(rendered)
                row["created_at"] = rendered.get("created_at")
                row["updated_at"] = rendered.get("updated_at")
                properties = rendered.get("properties") or {}
                row["properties"] = {
                    name: properties[name] for name in fields if name in properties
                }
                rows.append(row)
            _apply_overridden_names(session, rows)
        else:
            profiles = _existing_profiles_by_entity_id(session, [entity.id for entity in entities])
            aggregates = active_entity_aggregates(
                session, project_id=project_id, entity_ids=[entity.id for entity in entities]
            )
            # The profile filter checks the read operation: reuse the page's own
            # refusals when it reads for ``read``, else read them once for the
            # profiled records. Each record then gets its set (empty when none
            # is refused), so no profile reads its refusals on its own.
            profile_refused: dict[uuid.UUID, frozenset[str]]
            if operation == "read":
                profile_refused = refused
            elif required_operations("read"):
                profile_refused = operation_denials(
                    session, project_id, AssetKind.ENTITY, list(profiles), "read"
                )
            else:
                profile_refused = {}
            rows = [
                apply_active_entity_aggregate(
                    _attach_existing_profile(
                        session,
                        entity=entity,
                        rendered=rendered,
                        profile=profiles.get(entity.id),
                        refused=profile_refused.get(entity.id, frozenset()),
                    ),
                    aggregates.get(entity.id),
                )
                for entity, rendered in zip(entities, rendered_entities, strict=True)
            ]
    if view != "summary":
        # Protected values the caller may read, then the operation's field
        # refusals; whole-record refusals were dropped above.
        admit_rendered(
            session,
            AssetKind.ENTITY,
            project_id,
            rows,
            operation=operation,
            fields=fields,
            foldable_members=foldable_members,
        )
    unstamped = [row["id"] for row in rows if row.get("updated_at") is None]
    if unstamped:
        stamps = _record_timestamps(session, unstamped, project_id=project_id, tenant_id=tenant_id)
        for row in rows:
            if row.get("updated_at") is None and (stamp := stamps.get(row["id"])):
                row["created_at"], row["updated_at"] = stamp
    for entity, row in zip(entities, rows, strict=True):
        row["avatar_url"] = avatar_map.get(("entity", entity.id))
    if snapshot_as_of is not None:
        try:
            snapshots = read_entities_timeseries_snapshot(
                session,
                entities=entities,
                tenant_id=tenant_id,
                as_of=snapshot_as_of,
                property_names=frozenset(
                    snapshot_fields if snapshot_fields is not None else fields
                ),
            )
        except TimeSeriesReadError as exc:
            raise HTTPException(
                status_code=TIMESERIES_ERROR_STATUS.get(exc.kind, 500), detail=exc.detail
            ) from exc
        values = visible_snapshot_values(
            session, entities=entities, snapshots=snapshots, operation=operation
        )
        for entity, row in zip(entities, rows, strict=True):
            row["timeseries_snapshot"] = {
                "as_of": snapshot_as_of,
                "values": values.get(entity.id, []),
            }
    return rows


__all__ = [
    "MAX_FIELDS",
    "EntityView",
    "entity_summary_row",
    "hydrate_entity_rows",
    "visible_entities",
    "visible_entity_ids",
]
