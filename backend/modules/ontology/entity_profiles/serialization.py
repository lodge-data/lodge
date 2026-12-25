"""Serialization helpers for entity profiles."""

from __future__ import annotations

from collections.abc import Callable, Collection
from datetime import datetime
from typing import Any, Mapping

from backend.core.utils.datetime import to_aware_utc
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.modules.ontology.entity_profiles.claims import visible_claim_groups

ClaimGroupFilter = Callable[..., list[dict[str, Any]]]


def _utc(value: datetime | None) -> str | None:
    """ISO 8601 with its offset: the profile columns store naive UTC.

    A profile built in the request is aware and one read back is naive; both
    must render the same instant, or a client parses the naive one as local.
    """

    return to_aware_utc(value).isoformat() if value is not None else None


def entity_profile_to_public_dict(
    profile: EntityProfile,
    *,
    properties: Mapping[str, Any] | None,
    withheld: Collection[str] = (),
    claim_group_filter: ClaimGroupFilter = visible_claim_groups,
) -> dict[str, Any]:
    """Serialize a profile for API responses.

    ``properties`` is the caller's FILTERED view of the entity's properties, and it
    has no default. That is the enforcement mechanism, not a style choice: passing
    ``None`` means "no filter has been applied", and everything below keys off it
    -- the persisted copy of the property values is returned raw and the claim
    groups are unfiltered even though each carries its property's current value.
    ``withheld`` names the snapshot properties the filter removed: the generated
    summary may quote them, so it is blanked whenever any was withheld.

    ``None`` is still accepted, because one caller legitimately has no principal and
    must say so out loud rather than be silently handed everything. Requiring the
    argument is what turns that into a decision each call site states.
    """

    public_properties = dict(properties if properties is not None else profile.profile_properties)
    redact_summary = properties is not None and bool(withheld)
    claim_groups = (
        claim_group_filter(
            profile.claim_groups or [],
            public_properties,
            redact_context_summary=redact_summary,
        )
        if properties is not None
        else list(profile.claim_groups or [])
    )
    conflicts = (
        [group for group in claim_groups if group.get("has_conflict")]
        if properties is not None
        else list(profile.conflicts or [])
    )
    provenance_summary = dict(profile.provenance_summary or {})
    if properties is not None:
        provenance_summary.update(
            {
                "property_count": len(public_properties),
                "claim_group_count": len(claim_groups),
                "conflict_count": len(conflicts),
                "evidence_count": sum(
                    int(group.get("evidence_count") or 0) for group in claim_groups
                ),
            }
        )
    generated_fields = dict(profile.generated_fields or {})
    if properties is not None:
        generated_fields["properties"] = public_properties
        if redact_summary:
            generated_fields["summary"] = ""
    return {
        "id": str(profile.id),
        "entity_id": str(profile.entity_id),
        "display_name": profile.display_name,
        "summary": "" if redact_summary else profile.summary,
        "properties": public_properties,
        "claim_groups": claim_groups,
        "conflicts": conflicts,
        "provenance_summary": provenance_summary,
        "source_counts": dict(profile.source_counts or {}),
        "freshness": {
            "status": profile.freshness_status,
            "source_fingerprint": profile.source_fingerprint,
            "materialized_at": _utc(profile.materialized_at),
            "last_source_at": _utc(profile.last_source_at),
        },
        "user_edits": {
            "fields": list(profile.user_override_fields or []),
            "last_edited_at": _utc(profile.last_user_edit_at),
        },
        "generated_fields": generated_fields,
        "projection_run_id": str(profile.projection_run_id) if profile.projection_run_id else None,
    }
