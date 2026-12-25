"""Default resolution contract seeding and namespace registry setup."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import ColumnElement, or_, text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
    RESOLUTION_STRATEGY_DISABLED,
    RESOLUTION_STRATEGY_PROBABILISTIC_AUTO,
    EntityResolutionContract,
    IdentityNamespace,
)
from backend.modules.ontology.identity_resolution.candidates.entity_embedder import (
    default_entity_encoder_blocking_fields,
)
from backend.modules.ontology.identity_resolution.common import (
    _active_contract,
    _namespace_by_name,
    lock_resolution_contract_lineage,
)
from backend.modules.ontology.identity_resolution.contracts_validation import (
    default_activation_gate_config_for_strategy,
)
from backend.modules.ontology.identity_resolution.profiles import (
    default_resolution_profile_for_strategy,
    metadata_with_resolution_profile,
)
from backend.modules.ontology.identity_resolution.type_scope import (
    non_world_entity_types,
)
from backend.modules.ontology.identity_resolution.types import (
    DEFAULT_CANDIDATE_STORAGE_POLICY,
    DEFAULT_CLUSTER_VALIDATION_POLICY,
    DEFAULT_DETERMINISTIC_ONLY_ENTITY_TYPES,
    DEFAULT_DISABLED_ENTITY_TYPES,
    DEFAULT_HARD_NAMESPACES_BY_TYPE,
    DEFAULT_IDENTITY_NAMESPACES,
    DEFAULT_WEAK_NAMESPACES_BY_TYPE,
    _normalize_key,
    normalize_composite_key_config,
    normalize_identifier_role_config,
)

logger = logging.getLogger(__name__)


def seed_identity_namespaces(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
) -> list[IdentityNamespace]:
    """Ensure the built-in namespace registry exists for a tenant scope."""

    # TenantMixin stamps missing tenant IDs from ambient request context. Seeding
    # global namespaces from a tenant-scoped API request must therefore suppress
    # that ambient scope or the lookup and insert target different uniqueness keys.
    with tenant_scope(tenant_id):
        # One read for the whole registry: this runs several times per
        # materialization, and a lookup per built-in name was one round trip
        # each, twice over for tenant scopes.
        existing_by_name = _existing_namespaces(
            session,
            tenant_id=tenant_id,
            names=[str(config["name"]) for config in DEFAULT_IDENTITY_NAMESPACES],
        )
        rows: list[IdentityNamespace] = []
        for config in DEFAULT_IDENTITY_NAMESPACES:
            name = str(config["name"])
            existing = existing_by_name.get(name)
            if existing is not None:
                rows.append(existing)
                continue
            row = IdentityNamespace(
                tenant_id=tenant_id,
                name=name,
                display_name=str(config["display_name"]),
                description=str(config["description"]),
                value_kind=str(config["value_kind"]),
                active=True,
                metadata_json={"aliases": list(config["aliases"])},
            )
            session.add(row)
            try:
                session.flush()
            except IntegrityError:
                session.rollback()
                existing = _namespace_by_name(session, tenant_id=tenant_id, name=name)
                if existing is None:
                    raise
                row = existing
            rows.append(row)
        return rows


def _existing_namespaces(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    names: list[str],
) -> dict[str, IdentityNamespace]:
    """Registered rows by name; a tenant's own row wins over the global one."""

    scope: ColumnElement[bool] = col(IdentityNamespace.tenant_id).is_(None)
    if tenant_id is not None:
        scope = or_(col(IdentityNamespace.tenant_id) == tenant_id, scope)
    found: dict[str, IdentityNamespace] = {}
    for row in session.exec(
        select(IdentityNamespace).where(col(IdentityNamespace.name).in_(names), scope)
    ):
        if row.name not in found or row.tenant_id is not None:
            found[row.name] = row
    return found


def ensure_resolution_contract(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    actor_id: uuid.UUID | None = None,
) -> EntityResolutionContract:
    entity_type = _normalize_key(entity_type_name)
    hard = list(DEFAULT_HARD_NAMESPACES_BY_TYPE.get(entity_type, ()))
    weak = [
        item for item in DEFAULT_WEAK_NAMESPACES_BY_TYPE.get(entity_type, ()) if item not in hard
    ]
    strategy = _default_resolution_strategy(entity_type, hard)
    if strategy == RESOLUTION_STRATEGY_DISABLED:
        hard = []
        weak = []
    # Read unlocked first. This runs at the start of EVERY resolution run, and
    # a resolution pass commits only when it ends -- so locking before knowing a
    # refresh is due would let one multi-hour pass own the lineage throughout,
    # and every materialization completion for the type would queue behind it.
    # In the steady state no refresh is due and nothing is locked at all.
    row, satisfied = _contract_in_force(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type=entity_type,
        hard=hard,
        weak=weak,
        strategy=strategy,
    )
    if satisfied and row is not None:
        return row
    # A refresh looks due, so the decision has to be remade inside the critical
    # section: a concurrent writer may already have minted exactly this one.
    lock_resolution_contract_lineage(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=entity_type,
    )
    row, satisfied = _contract_in_force(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type=entity_type,
        hard=hard,
        weak=weak,
        strategy=strategy,
    )
    if satisfied and row is not None:
        return row
    splink_blocking_config: dict[str, Any] = {
        "blocking_rules": ["canonical_name_normalized", "weak_identifier"],
        "max_block_size": 200,
        "max_candidate_pairs": 100_000,
    }
    # Default the ANN lane to the project's configured embedder (or the in-house
    # encoder override), so semantic near-duplicates are surfaced as candidates
    # (not just exact-name / identifier matches). Only added WITH the encoder
    # fields, so there is no silent ANN blindness (validate_blocking_config
    # requires them).
    encoder_fields = default_entity_encoder_blocking_fields(session, project_id=project_id)
    if encoder_fields.get("embedding_provider") == "lodge_model_asset":
        encoder_fields["embedding_project_id"] = str(project_id)
    if encoder_fields:
        splink_blocking_config["blocking_rules"].append("embedding_ann")
        splink_blocking_config.update(encoder_fields)
    splink_comparison_config = {
        "name_similarity": "jaro_winkler",
        "weak_identifier_boost": 0.08,
    }
    if strategy == RESOLUTION_STRATEGY_DISABLED:
        hard = []
        weak = []
        splink_blocking_config = {}
        splink_comparison_config = {}
    elif not encoder_fields:
        logger.warning(
            "default resolution contract for %s blocks on name + identifiers only; "
            "deploy the default Lodge M2 Model Asset or configure a project embedder "
            "to enable semantic candidate blocking.",
            entity_type,
        )
    role_config = normalize_identifier_role_config({})
    composite_key_config = normalize_composite_key_config({})
    activation_gate_config = default_activation_gate_config_for_strategy(strategy)
    # The shared supersede path rather than a hand-built row: it disables this
    # scope's active lineage and copies every column the refresh does not state
    # by reflection over the mapper. A default-contract refresh is triggered by
    # namespace or strategy drift, which says nothing about the rest of the
    # policy -- and ``ensure_resolution_contract`` runs at the start of EVERY
    # resolution run, so a hand-built row meant one drifted namespace destroyed
    # every approved name rule on the type, silently, before the run began.
    #
    # Imported inside the function because ``contract_admin`` imports the
    # identity-resolution package surface, which imports this module.
    from backend.modules.ontology.identity_resolution.contract_admin import (
        supersede_contract,
    )

    row = supersede_contract(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=entity_type,
        current=row,
        strategy=strategy,
        hard_identifier_namespaces=hard,
        weak_identifier_namespaces=weak,
        identifier_role_config=role_config,
        composite_key_config=composite_key_config,
        splink_blocking_config=splink_blocking_config,
        splink_comparison_config=splink_comparison_config,
        cannot_link_rules=[
            {
                "kind": "conflicting_hard_identifier",
                "namespaces": hard,
            }
        ],
        survivorship_policy={
            "keeper_order": ["mention_count_desc", "source_count_desc", "created_at_asc"],
        },
        candidate_storage_policy=dict(DEFAULT_CANDIDATE_STORAGE_POLICY),
        qa_sample_size=200,
        activation_gate_config=activation_gate_config,
        cluster_validation_policy=dict(DEFAULT_CLUSTER_VALIDATION_POLICY),
        metadata_json=metadata_with_resolution_profile(
            {"default_contract": True},
            resolution_profile=default_resolution_profile_for_strategy(strategy),
        ),
        created_by=actor_id,
        updated_by=actor_id,
    )
    return row


def _contract_in_force(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type: str,
    hard: list[str],
    weak: list[str],
    strategy: str,
) -> tuple[EntityResolutionContract | None, bool]:
    """The active contract and whether it already states the default policy."""

    row = _active_contract(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=entity_type,
    )
    satisfied = row is not None and not _default_contract_needs_refresh(
        row,
        hard_identifier_namespaces=hard,
        weak_identifier_namespaces=weak,
        strategy=strategy,
    )
    return row, satisfied


def _default_contract_needs_refresh(
    contract: EntityResolutionContract,
    *,
    hard_identifier_namespaces: list[str],
    weak_identifier_namespaces: list[str],
    strategy: str,
) -> bool:
    if not (contract.metadata_json or {}).get("default_contract"):
        return False
    # Never let the default-refresh DOWNGRADE the champion. The refresh disables
    # the active contract and recreates a bare default (no embedding_ann, the
    # type's default strategy). For a type whose default strategy is weaker than
    # its configured one (e.g. person defaults to deterministic_only), that
    # silently drops the encoder/reranker ANN lane every run. Preserve any active
    # contract that uses the embedding-ANN lane or probabilistic scoring.
    active_blocking_rules = list(
        (contract.splink_blocking_config or {}).get("blocking_rules") or []
    )
    if "embedding_ann" in active_blocking_rules:
        return False
    if (
        contract.strategy == RESOLUTION_STRATEGY_PROBABILISTIC_AUTO
        and strategy != RESOLUTION_STRATEGY_PROBABILISTIC_AUTO
    ):
        return False
    return (
        contract.strategy != strategy
        or list(contract.hard_identifier_namespaces or []) != hard_identifier_namespaces
        or list(contract.weak_identifier_namespaces or []) != weak_identifier_namespaces
        or (
            strategy != RESOLUTION_STRATEGY_DISABLED
            and not dict(contract.activation_gate_config or {})
        )
    )


def ensure_default_resolution_contracts_for_project(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    actor_id: uuid.UUID | None = None,
    entity_type_name: str | None = None,
) -> list[EntityResolutionContract]:
    """Ensure active project entity types have an explicit default contract."""

    selected_type = _normalize_key(entity_type_name) if entity_type_name else None
    rows = session.execute(
        text(
            """
            SELECT e.entity_type
            FROM entities e
            WHERE e.project_id = :project_id
              AND ((:tenant_id IS NULL AND e.tenant_id IS NULL) OR e.tenant_id = :tenant_id)
              AND e.archived_at IS NULL
              AND (:entity_type_name IS NULL OR e.entity_type = :entity_type_name)
            GROUP BY e.entity_type
            """
        ),
        {
            "project_id": project_id,
            "tenant_id": tenant_id,
            "entity_type_name": selected_type,
        },
    ).all()
    # Only world-stratum types resolve: operational types are
    # process / system / provenance objects that never become resolution
    # candidates, so they get no default contract. Pre-stratification projects
    # (no type registry) treat every type as world, so nothing changes there.
    non_world = non_world_entity_types(session, tenant_id=tenant_id, project_id=project_id)
    # Sorted in Python on the key ``lock_resolution_contract_lineage`` hashes.
    # Ordering by the raw column in SQL instead would order by database
    # collation, where punctuation is weakened, so this loop and the
    # source-contract loop could take the same two lineage locks in opposite
    # order and deadlock. The set also collapses raw types sharing one key.
    # The stratum filter stays on the raw lowercase name, which is how
    # ``non_world_entity_types`` keys its own set.
    entity_types = sorted(
        {
            _normalize_key(str(row.entity_type))
            for row in rows
            if str(row.entity_type).strip().lower() not in non_world
        }
    )
    return [
        ensure_resolution_contract(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            entity_type_name=entity_type,
            actor_id=actor_id,
        )
        for entity_type in entity_types
    ]


def _default_resolution_strategy(entity_type: str, hard_namespaces: list[str]) -> str:
    if entity_type.startswith("derived_") or entity_type in DEFAULT_DISABLED_ENTITY_TYPES:
        return RESOLUTION_STRATEGY_DISABLED
    if not hard_namespaces:
        return RESOLUTION_STRATEGY_DISABLED
    if entity_type in DEFAULT_DETERMINISTIC_ONLY_ENTITY_TYPES:
        return RESOLUTION_STRATEGY_DETERMINISTIC_ONLY
    return RESOLUTION_STRATEGY_PROBABILISTIC_AUTO
