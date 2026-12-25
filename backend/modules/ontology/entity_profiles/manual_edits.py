"""Projection and provenance records for operator-authored profile edits."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from sqlmodel import Session

from backend.core.ontology.provenance.properties import (
    record_entity_property_provenance,
    value_fingerprint,
    value_type,
)
from backend.models.knowledge.entities import Entity
from backend.modules.assets import AssetKind
from backend.modules.ontology.entity_profiles.action_changes import USER_LAYER
from backend.modules.ontology.graph_facts.projectors import (
    GRAPH_FACT_MANUAL_PROJECTOR_ID,
    GRAPH_FACT_REVIEW_STAGE_STATUSES,
)
from backend.modules.ontology.projection.contract import (
    REVIEW_STATUS_MANUAL_ASSERTED,
    complete_projection_run,
    start_projection_run,
)

_MISSING = object()


def record_manual_profile_edit(
    session: Session,
    *,
    entity: Entity,
    actor_id: uuid.UUID | None,
    actor_email: str | None,
    previous_display_name: str | None | object = _MISSING,
    previous_summary: str | None | object = _MISSING,
    previous_aliases: list[str] | object = _MISSING,
    previous_properties: Mapping[str, Any] | None = None,
    display_name: str | None | object = _MISSING,
    summary: str | None | object = _MISSING,
    aliases: list[str] | object = _MISSING,
    properties: Mapping[str, Any] | None = None,
    property_sources: Mapping[str, Mapping[str, Any]] | None = None,
) -> tuple[uuid.UUID, dict[str, dict[str, Any]]]:
    """Record one manual edit as a projection run and per-field provenance.

    Values remain in the entity/profile records. Provenance stores the new
    value's standard fingerprint plus the prior value's fingerprint in emitter
    metadata, so history is attributable without copying sensitive payloads
    into the provenance or audit surfaces.

    A property named in ``property_sources`` came from somewhere other than the
    editor: its mapping (``source_kind``, ``source_id`` and any of
    ``source_locator``, ``document_id``, ``document_chunk_id``, ``quote``,
    ``quote_verification``) is recorded as the value's source instead of the
    entity.
    """

    changes: list[tuple[str, Any, Any]] = []
    if display_name is not _MISSING:
        changes.append(("canonical_name", previous_display_name, display_name))
    if summary is not _MISSING:
        changes.append(("context_summary", previous_summary, summary))
    if aliases is not _MISSING:
        changes.append(("aliases", previous_aliases, aliases))
    previous_properties = previous_properties or {}
    for name, new_value in (properties or {}).items():
        changes.append((name, previous_properties.get(name, _MISSING), new_value))
    if not changes:
        raise ValueError("manual profile edit must include at least one changed field")

    edit_id = uuid.uuid4()
    property_names = [name for name, _, _ in changes]
    run, envelope = start_projection_run(
        session,
        project_id=entity.project_id,
        tenant_id=entity.tenant_id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=entity.id,
        trigger_kind="manual_entity_profile_edit",
        projector_id=GRAPH_FACT_MANUAL_PROJECTOR_ID,
        write_scope=f"{GRAPH_FACT_MANUAL_PROJECTOR_ID}:profile:{entity.id}:{edit_id}",
        actor_id=actor_id,
        metadata={
            "manual_edit_id": str(edit_id),
            "entity_id": str(entity.id),
            "property_names": property_names,
        },
        stage_statuses=GRAPH_FACT_REVIEW_STAGE_STATUSES,
        review_status=REVIEW_STATUS_MANUAL_ASSERTED,
    )
    fingerprints: dict[str, dict[str, Any]] = {}
    for name, previous_value, new_value in changes:
        previous_present = previous_value is not _MISSING
        previous_fingerprint = value_fingerprint(previous_value) if previous_present else None
        previous_type = value_type(previous_value) if previous_present else None
        source = (property_sources or {}).get(name) or {
            "source_kind": AssetKind.ENTITY,
            "source_id": entity.id,
        }
        record_entity_property_provenance(
            session,
            project_id=entity.project_id,
            entity_id=entity.id,
            property_name=name,
            value=new_value,
            **source,
            tenant_id=entity.tenant_id,
            emitter={
                "kind": "manual_entity_profile_edit",
                "ownership_layer": USER_LAYER,
                "manual_edit_id": str(edit_id),
                "actor_id": str(actor_id) if actor_id is not None else None,
                "actor_email": actor_email,
                "previous_present": previous_present,
                "previous_value_fingerprint": previous_fingerprint,
                "previous_value_type": previous_type,
            },
            projection_envelope=envelope,
        )
        fingerprints[name] = {
            "before": previous_fingerprint,
            "after": value_fingerprint(new_value),
        }
    complete_projection_run(
        session,
        run,
        metadata={"manual_edit_id": str(edit_id), "fields_recorded": len(changes)},
    )
    return run.id, fingerprints


__all__ = ["record_manual_profile_edit"]
