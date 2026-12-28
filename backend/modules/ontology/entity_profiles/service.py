"""Entity profile materialization and manual override helpers."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any, Iterable, Literal, Mapping, cast

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

import backend.modules.ontology.entity_profiles.claims as _claims
import backend.modules.ontology.entity_profiles.shared as _shared
import backend.modules.ontology.entity_profiles.sources as _sources
import backend.modules.ontology.entity_profiles.summary as _summary
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.entity_ledger.store import (
    ledger_layers,
    load_ledger_rows,
    record_profile_patch,
)
from backend.modules.ontology.entity_profiles.bulk import (
    materialize_entity_profiles_for_ids as _bulk_materialize_entity_profiles_for_ids,
)
from backend.modules.ontology.entity_profiles.fingerprint import (
    entity_profile_source_fingerprint_from_sources as _entity_profile_source_fingerprint,
)
from backend.modules.ontology.entity_profiles.lifecycle import (
    mark_entity_profile_stale as _mark_entity_profile_stale,
)
from backend.modules.ontology.entity_profiles.materialization_inputs import materialization_entity
from backend.modules.ontology.entity_profiles.native_bulk import materialize_profiles_set_based
from backend.modules.ontology.entity_profiles.presentation import (
    entity_profile_to_public_dict,
)
from backend.modules.ontology.entity_profiles.presentation import (
    generated_summary as _generated_summary,
)
from backend.modules.ontology.entity_profiles.shared import (
    ACTIVE_PROVENANCE_STATUS,
    PROFILE_FRESH,
    PROFILE_MATERIALIZER_ID,
    PROFILE_MISSING,
    PROFILE_STALE,
    EntityProfileMaterializationSummary,
)
from backend.modules.ontology.entity_profiles.sources import ProfileSourceRow, ProfileSources
from backend.modules.ontology.property_values.service import sync_entity_property_values
from backend.modules.ontology.timeseries.native_shadow import shadowed_names
from backend.modules.permissions.data_access.operation_gate import (
    require_operation,
)

_PROFILE_NOT_PROVIDED = _shared.PROFILE_NOT_PROVIDED
_ProfileSourceRow = ProfileSourceRow
_ProfileSources = ProfileSources
_apply_overrides = _claims.apply_overrides
_bounded_property_name = _shared.bounded_property_name
_bounded_text = _shared.bounded_text
_claim_groups = _claims.claim_groups
_clean_profile_summary = _summary.clean_profile_summary
_deterministic_generated_summary = _summary.deterministic_generated_summary


def _effective_llm_summary(generate_llm_summary: bool) -> bool:
    """Use the same deployment setting for fingerprinting and generation."""

    return generate_llm_summary and _summary.profile_summary_llm_enabled()


_dt = _shared.dt
_json_safe = _shared.json_safe
_last_source_at = _sources.last_source_at
_latest_projection_run_id = _sources.latest_projection_run_id
_max_confidence = _claims.max_confidence
_override_updated_at = _claims.override_updated_at
_profile_properties = _claims.profile_properties
_profile_sources = _sources.profile_sources
_profile_sources_for_entities = _sources.profile_sources_for_entities
_profile_summary_prompt = _summary.profile_summary_prompt
_public_entity_properties = _shared.public_entity_properties
_source_counts = _sources.source_counts


MAX_PROFILE_ALIASES = 100


def _llm_generated_summary(
    session: Session,
    entity: Entity,
    properties: Mapping[str, Any],
    sources: ProfileSources,
) -> str | None:
    return _summary.llm_generated_summary(
        session,
        entity,
        properties,
        sources,
        prompt_builder=_profile_summary_prompt,
        summary_cleaner=_clean_profile_summary,
    )


def ensure_entity_profile(
    session: Session,
    entity: Entity,
    *,
    actor_id: uuid.UUID | None = None,
    generate_llm_summary: bool = True,
    sources: ProfileSources | None = None,
) -> EntityProfile:
    """Return a profile current with its sources, without ever calling a model."""

    profile, _ = ensure_profile_and_summary_state(
        session,
        entity,
        actor_id=actor_id,
        generate_llm_summary=generate_llm_summary,
        sources=sources,
    )
    return profile


def ensure_profile_and_summary_state(
    session: Session,
    entity: Entity,
    *,
    actor_id: uuid.UUID | None = None,
    generate_llm_summary: bool = True,
    sources: ProfileSources | None = None,
) -> tuple[EntityProfile, bool]:
    """The current profile, and whether it still waits for its model summary.

    A person or a page is waiting for this. When the sources changed, the
    values, claims and counts are rebuilt here with the plain summary; the
    model's summary is written later by a worker (``summary_refresh``), which
    the caller queues when the second value is true.
    ``generate_llm_summary`` says whether that summary is wanted: a profile
    that carries it is current too, and is not replaced by a plain one.
    """

    profile = get_entity_profile(session, entity.id)
    sources = sources or _profile_sources(session, entity)
    rendered = materialization_entity(session, entity)
    plain = _entity_profile_source_fingerprint(rendered, sources, generate_llm_summary=False)
    written = (
        _entity_profile_source_fingerprint(rendered, sources, generate_llm_summary=True)
        if _effective_llm_summary(generate_llm_summary)
        else plain
    )
    if profile is None or profile.source_fingerprint not in (plain, written):
        # Only a write takes the lock: the fresh read path stays one lookup.
        _serialize_profile_writes(session, entity.id)
        profile = get_entity_profile(session, entity.id)
        if profile is None or profile.source_fingerprint not in (plain, written):
            profile = materialize_entity_profile(
                session, entity, actor_id=actor_id, source_fingerprint=plain, sources=sources
            )
    elif profile.freshness_status != PROFILE_FRESH:
        profile.freshness_status = PROFILE_FRESH
        session.add(profile)
        session.flush()
    return profile, profile.source_fingerprint != written


def _serialize_profile_writes(session: Session, entity_id: uuid.UUID) -> None:
    """Hold this entity's profile for the transaction before get-or-create.

    A page fires several reads of an entity; without a profile each read
    found none and each inserted one, and the second died on the unique key
    (``uq_entity_profiles_entity``) with the page stuck on its skeletons.
    The lock makes the second reader wait and then find the first's row.
    """
    if session.get_bind().dialect.name != "postgresql":
        return
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"entity_profile:{entity_id}"},
    )


def get_entity_profile(
    session: Session, entity_id: uuid.UUID, *, for_update: bool = False
) -> EntityProfile | None:
    stmt = select(EntityProfile).where(col(EntityProfile.entity_id) == entity_id)
    if for_update:
        stmt = stmt.with_for_update()
    return session.scalars(stmt).one_or_none()


def mark_entity_profile_stale(session: Session, entity_id: uuid.UUID) -> None:
    """Mark an existing profile for regeneration after source changes."""

    _mark_entity_profile_stale(session, entity_id, get_profile=get_entity_profile)


def entity_profile_source_fingerprint(
    session: Session,
    entity: Entity,
    *,
    generate_llm_summary: bool = True,
) -> str:
    """Fingerprint source rows that feed the derived profile."""

    generate_llm_summary = _effective_llm_summary(generate_llm_summary)
    sources = _profile_sources(session, entity)
    return _entity_profile_source_fingerprint(
        materialization_entity(session, entity),
        sources,
        generate_llm_summary=generate_llm_summary,
    )


def materialize_entity_profile(
    session: Session,
    entity: Entity,
    *,
    actor_id: uuid.UUID | None = None,
    source_fingerprint: str | None = None,
    generate_llm_summary: bool = False,
    sources: "ProfileSources | None" = None,
    existing_profile: EntityProfile | None | object = _PROFILE_NOT_PROVIDED,
    flush: bool = True,
) -> EntityProfile:
    """Regenerate the profile read model for one entity.

    ``generate_llm_summary`` waits for a model, so only background work asks for it.
    """

    generate_llm_summary = _effective_llm_summary(generate_llm_summary)
    existing: EntityProfile | None
    if existing_profile is _PROFILE_NOT_PROVIDED:
        existing = get_entity_profile(session, entity.id)
    else:
        existing = cast(EntityProfile | None, existing_profile)
    # A profile that is missing (pruned, or never built) starts from the
    # ledger, which holds every edit; an existing one is the copy kept equal to it.
    ledger_actions: dict[str, Any] = {}
    if existing is not None:
        overrides = dict(existing.user_overrides or {})
    else:
        overrides, ledger_actions = ledger_layers(load_ledger_rows(session, [entity])[entity.id])
    override_aliases = overrides.get("aliases")
    if isinstance(override_aliases, list):
        entity.aliases = [str(value) for value in override_aliases]
        session.add(entity)
    sources = sources or _profile_sources(session, entity)
    source_fingerprint = source_fingerprint or _entity_profile_source_fingerprint(
        materialization_entity(session, entity),
        sources,
        generate_llm_summary=generate_llm_summary,
    )
    generated_properties = _profile_properties(materialization_entity(session, entity))
    generated = {
        "display_name": entity.canonical_name,
        "summary": _generated_summary(
            entity,
            generated_properties,
            sources,
            session=session,
            generate_llm_summary=generate_llm_summary,
            llm_generator=_llm_generated_summary,
            deterministic_generator=_deterministic_generated_summary,
        ),
        "properties": generated_properties,
    }
    display_name, summary, profile_properties, override_fields = _apply_overrides(
        generated,
        _without_shadowed_property_overrides(overrides, entity),
    )
    claim_groups = _claim_groups(
        entity=entity,
        profile_properties=profile_properties,
        property_rows=sources.property_rows,
    )
    conflicts = [group for group in claim_groups if group.get("has_conflict")]
    source_counts = _source_counts(sources)
    last_source_at = _last_source_at(entity, sources)
    projection_run_id = _latest_projection_run_id(sources)
    now = utcnow()

    values: dict[str, Any] = {
        "tenant_id": entity.tenant_id,
        "project_id": entity.project_id,
        "entity_id": entity.id,
        "display_name": display_name,
        "summary": summary,
        "profile_properties": profile_properties,
        "claim_groups": claim_groups,
        "conflicts": conflicts,
        "provenance_summary": {
            "property_count": len(profile_properties),
            "claim_group_count": len(claim_groups),
            **_claims.profile_provenance_metadata(
                entity=entity,
                profile_properties=profile_properties,
                property_rows=sources.property_rows,
            ),
            "conflict_count": len(conflicts),
            "evidence_count": sum(int(group.get("evidence_count") or 0) for group in claim_groups),
        },
        "source_counts": source_counts,
        "generated_fields": {
            "display_name": generated["display_name"],
            "summary": generated["summary"],
            "properties": generated["properties"],
        },
        "user_overrides": overrides,
        "user_override_fields": override_fields,
        "freshness_status": PROFILE_FRESH,
        "source_fingerprint": source_fingerprint,
        "materialized_at": now,
        "last_source_at": last_source_at,
        "last_user_edit_at": _override_updated_at(overrides),
        "projection_run_id": projection_run_id,
    }
    if existing is None:
        values["action_writeback"] = ledger_actions
    if existing is None and flush:
        # The caller's read can be stale (a concurrent writer, a caller that
        # passed a cached None). An insert that lands on the unique key
        # becomes an update of the row that is there, never a failed page.
        # Earlier pending work is flushed first so the savepoint holds this
        # one insert; a batching caller (``flush=False``) keeps its single
        # flush and its own error surface.
        session.flush()
        try:
            with session.begin_nested():
                profile = EntityProfile(**values)
                session.add(profile)
                session.flush()
            return profile
        except IntegrityError:
            existing = get_entity_profile(session, entity.id)
            if existing is None:
                raise
            values.pop("action_writeback")
    if existing is None:
        profile = EntityProfile(**values)
    else:
        profile = existing
        for key, value in values.items():
            setattr(profile, key, value)
    session.add(profile)
    if flush:
        session.flush()
    return profile


def materialize_entity_profiles_for_ids(
    session: Session,
    entity_ids: Iterable[uuid.UUID],
    *,
    actor_id: uuid.UUID | None = None,
    generate_llm_summaries: bool = True,
    large_run: bool = False,
    stage_recorder: Callable[[str, float, int | None], None] | None = None,
    stage_timer: Callable[[], float] | None = None,
) -> EntityProfileMaterializationSummary:
    if large_run and not generate_llm_summaries and session.get_bind().dialect.name == "postgresql":
        return materialize_profiles_set_based(
            session,
            list(entity_ids),
            actor_id=actor_id,
            stage_recorder=stage_recorder,
            **({"stage_timer": stage_timer} if stage_timer is not None else {}),
        )
    return _bulk_materialize_entity_profiles_for_ids(
        session,
        entity_ids,
        actor_id=actor_id,
        generate_llm_summaries=generate_llm_summaries,
        effective_llm_summary=_effective_llm_summary,
        profile_sources_for_entities=_profile_sources_for_entities,
        source_fingerprint=_entity_profile_source_fingerprint,
        materialize_profile=materialize_entity_profile,
    )


def _without_shadowed_property_overrides(
    overrides: dict[str, Any], entity: Entity
) -> dict[str, Any]:
    """``overrides`` as applied: none for a property shown from the entity's own history.

    A value that is the latest point of a dated history is never a person's
    flat edit (flat writes to it are refused), so an override stored for it
    is stale and would mask the history. The stored overrides are kept as the
    record of the edit; only the profile ignores them.
    """

    properties = overrides.get("properties")
    shadowed = shadowed_names(entity)
    if not shadowed or not isinstance(properties, dict):
        return overrides
    return {
        **overrides,
        "properties": {k: v for k, v in properties.items() if k not in shadowed},
    }


def require_profile_write(session: Session, entity: Entity, property_names: Iterable[str]) -> None:
    """Refuse unless the principal may write the record and each named property.

    Raises :class:`~backend.modules.permissions.data_access.operation_gate.OperationRefused`
    when the record itself is refused, and its subclass ``FieldWriteRefused``
    naming the sent fields when only a field is. The label, summary and
    aliases are record fields: the whole-record write requirement covers them.
    A named property whose protected value or write requirement the principal
    does not satisfy is refused, so an edit can neither reveal nor overwrite a
    value that person may not read; properties the edit does not name are not
    consulted.
    """

    names = tuple(dict.fromkeys(str(name) for name in property_names))
    require_operation(
        session, entity.project_id, AssetKind.ENTITY, entity.id, "write", properties=names
    )


def update_entity_profile_overrides(
    session: Session,
    entity: Entity,
    *,
    actor_id: uuid.UUID | None,
    authority: Literal["principal", "system"],
    display_name: str | None = None,
    summary: str | None = None,
    aliases: Iterable[str] | None = None,
    properties: Mapping[str, Any] | None = None,
) -> EntityProfile | None:
    """Persist manual overrides and rematerialize the entity profile.

    ``authority="principal"`` requires the canonical ``write`` operation for the
    transaction's principal on the record and on every edited property, so the
    write can neither reveal nor overwrite a value that person may not read.
    ``"system"`` is reserved for decisions authorized by another operation.
    """

    if authority != "system":
        require_profile_write(session, entity, properties or {})

    from backend.modules.ontology.entity_profiles.override_patch import (
        apply_entity_patch,
        profile_override_patch,
    )

    patch = profile_override_patch(
        entity,
        actor_id=actor_id,
        display_name=display_name,
        summary=summary,
        aliases=aliases,
        properties=properties,
    )
    if authority == "principal":
        from backend.modules.ontology.operations.protected_values import withheld_record_ids

        if withheld_record_ids(session, AssetKind.ENTITY, [entity.id]):
            from backend.modules.ontology.entity_profiles.current_edit import (
                current_principal_user,
                write_current_profile_patch,
            )

            return write_current_profile_patch(
                session, entity, current_principal_user(session), patch, actor_id=actor_id
            )
    profile = ensure_entity_profile(session, entity, actor_id=actor_id)
    if patch:
        record_profile_patch(session, entity, patch)
        overrides = dict(profile.user_overrides or {})
        previous_properties = dict(overrides.get("properties") or {})
        overrides.update(patch)
        if "properties" in patch:
            overrides["properties"] = {**previous_properties, **patch["properties"]}
        apply_entity_patch(entity, patch)
        profile.user_overrides = overrides
        profile.last_user_edit_at = utcnow()
        profile.freshness_status = PROFILE_STALE
        session.add(entity)
        session.add(profile)
        session.flush()
        sync_entity_property_values(session, entity)
    return materialize_entity_profile(session, entity, actor_id=actor_id)


def preserve_entity_profile_display_name_override(
    session: Session,
    entity: Entity,
    *,
    actor_id: uuid.UUID | None,
) -> EntityProfile | None:
    """Record an entity rename as a user profile override."""

    return update_entity_profile_overrides(
        session,
        entity,
        actor_id=actor_id,
        # The rename already happened and was authorized on its own route; this
        # only records it as an override.
        authority="system",
        display_name=entity.canonical_name,
    )


__all__ = [
    "ACTIVE_PROVENANCE_STATUS",
    "EntityProfileMaterializationSummary",
    "PROFILE_FRESH",
    "PROFILE_MATERIALIZER_ID",
    "PROFILE_MISSING",
    "PROFILE_STALE",
    "ensure_entity_profile",
    "ensure_profile_and_summary_state",
    "entity_profile_source_fingerprint",
    "entity_profile_to_public_dict",
    "get_entity_profile",
    "mark_entity_profile_stale",
    "materialize_entity_profile",
    "materialize_entity_profiles_for_ids",
    "preserve_entity_profile_display_name_override",
    "require_profile_write",
    "update_entity_profile_overrides",
]
