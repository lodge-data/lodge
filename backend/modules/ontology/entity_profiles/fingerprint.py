"""Source fingerprinting for entity profile materialization."""

from __future__ import annotations

from datetime import datetime, timezone

from backend.models.knowledge.entities import Entity
from backend.modules.ontology.entity_profiles.shared import (
    DETERMINISTIC_PROFILE_SUMMARY_GENERATOR_VERSION,
    PROFILE_SUMMARY_GENERATOR_VERSION,
    json_safe,
    profile_source_v3_fingerprint,
    public_entity_properties,
)
from backend.modules.ontology.entity_profiles.sources import ProfileSources


def _aware_timestamp(value: datetime | None) -> str | None:
    """Render a UTC timestamp with its offset, matching native PostgreSQL rendering."""

    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def _loaded_timestamp(value: datetime | None) -> str | None:
    """Render a timestamp as its column holds it; stored LLM fingerprints use this."""

    if value is not None and value.tzinfo is None:
        return value.isoformat()
    return _aware_timestamp(value)


def entity_profile_source_fingerprint_from_sources(
    entity: Entity,
    sources: ProfileSources,
    *,
    generate_llm_summary: bool,
) -> str:
    """Fingerprint already-loaded profile sources."""

    summary_generator_version = (
        PROFILE_SUMMARY_GENERATOR_VERSION
        if generate_llm_summary
        else DETERMINISTIC_PROFILE_SUMMARY_GENERATOR_VERSION
    )
    # Bulk and native deterministic runs read every clock as timestamptz, while
    # the ORM loader keeps plain columns naive. Both must give one fingerprint,
    # or each page read rewrites the profile a bulk run just wrote.
    timestamp = _loaded_timestamp if generate_llm_summary else _aware_timestamp
    payload = {
        "entity": {
            "id": str(entity.id),
            "profile_summary_generator": summary_generator_version,
            "updated_at": timestamp(entity.updated_at),
            "canonical_name": entity.canonical_name,
            "aliases": sorted(str(item) for item in (entity.aliases or [])),
            "properties": json_safe(public_entity_properties(entity.properties)),
            "mention_count": entity.mention_count,
            "source_documents": sorted(str(item) for item in (entity.source_documents or [])),
            "context_summary": entity.context_summary or "",
            "archived_at": timestamp(entity.archived_at),
        },
        "property_provenance": [
            {
                "id": str(row.id),
                "property_name": row.property_name,
                "value_fingerprint": row.value_fingerprint,
                "source_kind": row.source_kind,
                "source_id": str(row.source_id),
                "status": row.status,
                "updated_at": timestamp(row.updated_at),
                "projection_run_id": str(row.projection_run_id) if row.projection_run_id else None,
            }
            for row in sources.property_rows
        ],
        "tabular_contributions": [
            {
                "id": str(row.id),
                "mapping_id": str(row.mapping_id),
                "row_key": row.row_key,
                "updated_at": timestamp(row.updated_at),
            }
            for row in sources.tabular_rows
        ],
        "document_contributions": [
            {
                "id": str(row.id),
                "document_id": str(row.document_id),
                "mention_count": row.mention_count,
                "updated_at": timestamp(row.updated_at),
            }
            for row in sources.document_rows
        ],
        "source_contributions": [
            {
                "id": str(row.id),
                "source_asset_kind": row.source_asset_kind,
                "source_asset_id": str(row.source_asset_id),
                "contribution_key": row.contribution_key,
                "status": row.status,
                "updated_at": timestamp(row.updated_at),
            }
            for row in sources.source_rows
        ],
    }
    return profile_source_v3_fingerprint(payload)
