"""Retention helpers for optional entity profile read-model rows."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlmodel import Session


@dataclass(frozen=True)
class EntityProfilePruneResult:
    candidate_profiles: int
    profiles_pruned: int
    profiles_preserved_by_user_override: int
    dry_run: bool


def prune_profiles_for_disabled_resolution_contracts(
    session: Session,
    *,
    tenant_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    dry_run: bool = False,
    preserve_user_overrides: bool = True,
) -> EntityProfilePruneResult:
    """Delete optional profile caches for entity types whose contract disables ER.

    Disabled resolution contracts are used for row/fact/edge-like entity types
    where the contribution rows are the durable evidence and profile claim-group
    consolidation is only a cache. User-curated profile overrides are preserved
    by default because deleting those would drop manual cleanup state.
    """

    params = {
        "tenant_id": tenant_id,
        "tenant_filter_enabled": tenant_id is not None,
        "project_id": project_id,
        "project_filter_enabled": project_id is not None,
        "preserve_user_overrides": preserve_user_overrides,
    }
    counts = session.execute(
        text(_DISABLED_CONTRACT_PROFILE_COUNT_SQL),
        params,
    ).one()
    candidate_profiles = int(counts.candidate_profiles or 0)
    profiles_preserved_by_user_override = int(counts.preserved_profiles or 0)
    if not preserve_user_overrides:
        profiles_preserved_by_user_override = 0
    if dry_run or (
        preserve_user_overrides and candidate_profiles == profiles_preserved_by_user_override
    ):
        return EntityProfilePruneResult(
            candidate_profiles=candidate_profiles,
            profiles_pruned=0,
            profiles_preserved_by_user_override=profiles_preserved_by_user_override,
            dry_run=dry_run,
        )

    pruned = session.execute(
        text(_DISABLED_CONTRACT_PROFILE_DELETE_SQL),
        params,
    ).one()
    return EntityProfilePruneResult(
        candidate_profiles=candidate_profiles,
        profiles_pruned=int(pruned.profiles_pruned or 0),
        profiles_preserved_by_user_override=profiles_preserved_by_user_override,
        dry_run=False,
    )


_DISABLED_CONTRACT_PROFILE_COUNT_SQL = """
    WITH ranked_contracts AS (
        SELECT
            contract.tenant_id,
            contract.project_id,
            contract.entity_type_name,
            contract.strategy,
            row_number() OVER (
                PARTITION BY
                    contract.tenant_id,
                    contract.project_id,
                    contract.entity_type_name
                ORDER BY contract.version DESC, contract.id DESC
            ) AS row_number
        FROM entity_resolution_contracts contract
        WHERE contract.enabled IS TRUE
          AND contract.project_id IS NOT NULL
          AND (:project_filter_enabled IS FALSE OR contract.project_id = :project_id)
          AND (
            :tenant_filter_enabled IS FALSE
            OR (
                (:tenant_id IS NULL AND contract.tenant_id IS NULL)
                OR contract.tenant_id = :tenant_id
            )
          )
    ),
    disabled_contracts AS (
        SELECT tenant_id, project_id, entity_type_name
        FROM ranked_contracts
        WHERE row_number = 1
          AND strategy = 'disabled'
    ),
    candidate_profiles AS (
        SELECT
            profile.id,
            (
                profile.last_user_edit_at IS NOT NULL
                OR profile.user_overrides != '{}'::jsonb
                OR jsonb_array_length(profile.user_override_fields) > 0
            ) AS has_user_override
        FROM entity_profiles profile
        JOIN entities entity ON entity.id = profile.entity_id
        JOIN disabled_contracts contract
          ON contract.project_id = entity.project_id
         AND contract.entity_type_name = entity.entity_type
         AND (
            (contract.tenant_id IS NULL AND entity.tenant_id IS NULL)
            OR contract.tenant_id = entity.tenant_id
         )
        WHERE (:project_filter_enabled IS FALSE OR profile.project_id = :project_id)
          AND (
            :tenant_filter_enabled IS FALSE
            OR (
                (:tenant_id IS NULL AND profile.tenant_id IS NULL)
                OR profile.tenant_id = :tenant_id
            )
          )
    )
    SELECT
        count(*)::bigint AS candidate_profiles,
        count(*) FILTER (WHERE has_user_override)::bigint AS preserved_profiles
    FROM candidate_profiles
    """

_DISABLED_CONTRACT_PROFILE_DELETE_SQL = """
    WITH ranked_contracts AS (
        SELECT
            contract.tenant_id,
            contract.project_id,
            contract.entity_type_name,
            contract.strategy,
            row_number() OVER (
                PARTITION BY
                    contract.tenant_id,
                    contract.project_id,
                    contract.entity_type_name
                ORDER BY contract.version DESC, contract.id DESC
            ) AS row_number
        FROM entity_resolution_contracts contract
        WHERE contract.enabled IS TRUE
          AND contract.project_id IS NOT NULL
          AND (:project_filter_enabled IS FALSE OR contract.project_id = :project_id)
          AND (
            :tenant_filter_enabled IS FALSE
            OR (
                (:tenant_id IS NULL AND contract.tenant_id IS NULL)
                OR contract.tenant_id = :tenant_id
            )
          )
    ),
    disabled_contracts AS (
        SELECT tenant_id, project_id, entity_type_name
        FROM ranked_contracts
        WHERE row_number = 1
          AND strategy = 'disabled'
    ),
    candidate_profiles AS (
        SELECT
            profile.id,
            (
                profile.last_user_edit_at IS NOT NULL
                OR profile.user_overrides != '{}'::jsonb
                OR jsonb_array_length(profile.user_override_fields) > 0
            ) AS has_user_override
        FROM entity_profiles profile
        JOIN entities entity ON entity.id = profile.entity_id
        JOIN disabled_contracts contract
          ON contract.project_id = entity.project_id
         AND contract.entity_type_name = entity.entity_type
         AND (
            (contract.tenant_id IS NULL AND entity.tenant_id IS NULL)
            OR contract.tenant_id = entity.tenant_id
         )
        WHERE (:project_filter_enabled IS FALSE OR profile.project_id = :project_id)
          AND (
            :tenant_filter_enabled IS FALSE
            OR (
                (:tenant_id IS NULL AND profile.tenant_id IS NULL)
                OR profile.tenant_id = :tenant_id
            )
          )
    ),
    deletable AS (
        SELECT id
        FROM candidate_profiles
        WHERE (:preserve_user_overrides IS FALSE OR NOT has_user_override)
    ),
    deleted AS (
        DELETE FROM entity_profiles profile
        USING deletable
        WHERE profile.id = deletable.id
        RETURNING 1
    )
    SELECT count(*)::bigint AS profiles_pruned
    FROM deleted
    """


__all__ = [
    "EntityProfilePruneResult",
    "prune_profiles_for_disabled_resolution_contracts",
]
