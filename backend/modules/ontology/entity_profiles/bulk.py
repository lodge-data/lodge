"""Bounded bulk profile materialization orchestration."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.modules.ontology.entity_profiles.materialization_inputs import materialization_entity
from backend.modules.ontology.entity_profiles.shared import (
    PROFILE_BULK_BATCH_SIZE,
    PROFILE_FRESH,
    EntityProfileMaterializationSummary,
)

_SEEN_TABLE = "profile_materialization_seen_ids"


def _new_ids(session: Session, ids: list[uuid.UUID]) -> list[uuid.UUID]:
    """Deduplicate against a transaction-local PostgreSQL scratch ledger."""

    values = [str(entity_id) for entity_id in ids]
    return list(
        session.execute(
            text(
                f"INSERT INTO {_SEEN_TABLE} (entity_id) "
                "SELECT value::uuid FROM unnest(CAST(:ids AS uuid[])) AS value "
                "ON CONFLICT DO NOTHING RETURNING entity_id"
            ),
            {"ids": values},
        ).scalars()
    )


def materialize_entity_profiles_for_ids(
    session: Session,
    entity_ids: Iterable[uuid.UUID],
    *,
    actor_id: uuid.UUID | None,
    generate_llm_summaries: bool,
    effective_llm_summary: Callable[[bool], bool],
    profile_sources_for_entities: Callable[..., dict[uuid.UUID, Any]],
    source_fingerprint: Callable[..., str],
    materialize_profile: Callable[..., Any],
) -> EntityProfileMaterializationSummary:
    """Materialize profiles with bounded Python state and exact run dedupe."""

    generate_llm_summaries = effective_llm_summary(generate_llm_summaries)
    session.execute(
        text(
            f"CREATE TEMP TABLE IF NOT EXISTS {_SEEN_TABLE} ("
            "entity_id uuid PRIMARY KEY) ON COMMIT DROP"
        )
    )
    # A Session may invoke this helper more than once inside one outer
    # transaction. Scope the ledger to this invocation, not the transaction.
    session.execute(text(f"TRUNCATE TABLE {_SEEN_TABLE}"))
    materialized = refreshed = reused = missing = 0
    pending: list[uuid.UUID] = []
    pending_seen: set[uuid.UUID] = set()

    def process(batch_ids: list[uuid.UUID]) -> tuple[int, int, int, int]:
        if not batch_ids:
            return 0, 0, 0, 0
        unique_ids = _new_ids(session, batch_ids)
        if not unique_ids:
            return 0, 0, 0, 0
        entities = {
            row.id: row
            for row in session.scalars(select(Entity).where(col(Entity.id).in_(unique_ids))).all()
        }
        profiles = {
            row.entity_id: row
            for row in session.scalars(
                select(EntityProfile).where(col(EntityProfile.entity_id).in_(unique_ids))
            ).all()
        }
        sources = profile_sources_for_entities(
            session, unique_ids, lightweight=not generate_llm_summaries
        )
        local_materialized = local_refreshed = local_reused = local_missing = 0
        for entity_id in unique_ids:
            entity = entities.get(entity_id)
            if entity is None:
                local_missing += 1
                continue
            before = profiles.get(entity_id)
            before_fingerprint = before.source_fingerprint if before is not None else None
            loaded_sources = sources[entity_id]
            fingerprint = source_fingerprint(
                materialization_entity(session, entity),
                loaded_sources,
                generate_llm_summary=generate_llm_summaries,
            )
            if before is None or before.source_fingerprint != fingerprint:
                profile = materialize_profile(
                    session,
                    entity,
                    actor_id=actor_id,
                    source_fingerprint=fingerprint,
                    generate_llm_summary=generate_llm_summaries,
                    sources=loaded_sources,
                    existing_profile=before,
                    flush=False,
                )
            else:
                profile = before
                if profile.freshness_status != PROFILE_FRESH:
                    profile.freshness_status = PROFILE_FRESH
                    session.add(profile)
            if before is None:
                local_materialized += 1
            elif before_fingerprint != profile.source_fingerprint:
                local_refreshed += 1
            else:
                local_reused += 1
        session.flush()
        return local_materialized, local_refreshed, local_reused, local_missing

    def flush_pending() -> None:
        nonlocal materialized, refreshed, reused, missing, pending, pending_seen
        counts = process(pending)
        materialized += counts[0]
        refreshed += counts[1]
        reused += counts[2]
        missing += counts[3]
        pending, pending_seen = [], set()

    for item in entity_ids:
        entity_id = uuid.UUID(str(item))
        if entity_id in pending_seen:
            continue
        pending_seen.add(entity_id)
        pending.append(entity_id)
        if len(pending) >= PROFILE_BULK_BATCH_SIZE:
            flush_pending()
    flush_pending()
    return EntityProfileMaterializationSummary(
        profiles_materialized=materialized,
        profiles_refreshed=refreshed,
        profiles_reused=reused,
        missing_entities=missing,
    )
