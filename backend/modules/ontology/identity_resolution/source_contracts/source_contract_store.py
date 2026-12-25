"""Persistence for source-defined resolution contracts."""

from __future__ import annotations

import uuid
from collections import defaultdict
from typing import Any

from sqlmodel import Session, col, select

from backend.models.knowledge.identity_resolution import (
    RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
    EntityResolutionContract,
)
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.identity_resolution.common import (
    lock_resolution_contract_lineage,
)
from backend.modules.ontology.identity_resolution.profiles import (
    RESOLUTION_PROFILE_STRUCTURED_DETERMINISTIC,
    metadata_with_resolution_profile,
    resolution_profile_from_metadata,
)
from backend.modules.ontology.identity_resolution.source_contracts.gate_policy import (
    preserve_operator_activation_gates,
)
from backend.modules.ontology.identity_resolution.source_contracts.namespace_policy import (
    preserve_declared_composite_keys,
    preserve_declared_identifier_roles,
    preserve_non_tabular_namespace_policy,
)
from backend.modules.ontology.identity_resolution.source_contracts.source_contract_merge import (
    merge_activation_gates,
    merge_composite_keys,
    merge_identifier_roles,
    same_composite_keys,
)
from backend.modules.ontology.identity_resolution.source_contracts.source_contracts import (
    CompiledSourceIdentityContract,
    compile_tabular_source_identity_contract,
)
from backend.modules.ontology.identity_resolution.types import (
    DEFAULT_CANDIDATE_STORAGE_POLICY,
    DEFAULT_CLUSTER_VALIDATION_POLICY,
    InvalidResolutionContractError,
    _normalize_key,
)


def ensure_source_defined_resolution_contract_for_mapping(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None = None,
) -> EntityResolutionContract | None:
    compiled = compile_tabular_source_identity_contract(
        mapping_config=dict(mapping.mapping_config or {}),
        mapping_id=mapping.id,
        datatable_id=mapping.datatable_id,
        schema_fingerprint=mapping.schema_fingerprint,
    )
    if compiled is None:
        return None
    return _ensure_source_defined_resolution_contract_for_entity_type(
        session,
        tenant_id=tenant_id,
        project_id=mapping.project_id,
        entity_type_name=compiled.entity_type_name,
        actor_id=actor_id,
    )


def ensure_source_defined_resolution_contracts_for_project(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    actor_id: uuid.UUID | None = None,
    entity_type_name: str | None = None,
) -> list[EntityResolutionContract]:
    stmt = (
        select(TabularOntologyMapping)
        .where(col(TabularOntologyMapping.project_id) == project_id)
        .where(col(TabularOntologyMapping.status) == "active")
        .order_by(
            col(TabularOntologyMapping.approved_at).asc(),
            col(TabularOntologyMapping.id).asc(),
        )
    )
    if entity_type_name is not None:
        stmt = stmt.where(
            TabularOntologyMapping.mapping_config["entity_type"].astext
            == _normalize_key(entity_type_name)
        )
    if tenant_id is None:
        stmt = stmt.where(col(TabularOntologyMapping.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(TabularOntologyMapping.tenant_id) == tenant_id)

    grouped: dict[str, list[TabularOntologyMapping]] = defaultdict(list)
    for mapping in session.exec(stmt):
        compiled = compile_tabular_source_identity_contract(
            mapping_config=dict(mapping.mapping_config or {}),
            mapping_id=mapping.id,
            datatable_id=mapping.datatable_id,
            schema_fingerprint=mapping.schema_fingerprint,
        )
        if compiled is None:
            continue
        grouped[compiled.entity_type_name].append(mapping)

    contracts: list[EntityResolutionContract] = []
    for entity_type in sorted(grouped):
        contract = _ensure_source_defined_resolution_contract_for_entity_type(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            entity_type_name=entity_type,
            mappings=grouped[entity_type],
            actor_id=actor_id,
        )
        if contract is not None:
            contracts.append(contract)
    return contracts


def _ensure_source_defined_resolution_contract_for_entity_type(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    actor_id: uuid.UUID | None,
    mappings: list[TabularOntologyMapping] | None = None,
) -> EntityResolutionContract | None:
    desired = _compile_current_source_contract(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=entity_type_name,
        mappings=mappings,
    )
    if desired is None:
        return None
    # Every materialization run re-syncs this contract, so a burst of runs for
    # mappings that share an entity type all reach here at once. Read unlocked
    # first: the contract already states this identity for all but the first of
    # them, and locking that no-op would hold the lineage to each run's commit
    # for nothing.
    current, resolved = _contract_in_force(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        desired=desired,
    )
    if current is not None and _contract_matches(current, resolved):
        return current
    # A write looks due. Remake the decision inside the critical section, or
    # each of those runs reads the same ``max(version)`` and all but one dies on
    # ``uq_entity_resolution_contract_version``.
    lock_resolution_contract_lineage(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=desired.entity_type_name,
    )
    current, resolved = _contract_in_force(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        desired=desired,
    )
    if current is not None and _contract_matches(current, resolved):
        return current
    return _supersede_with_source_defined_contract(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        current=current,
        desired=resolved,
        actor_id=actor_id,
    )


def _contract_in_force(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    desired: CompiledSourceIdentityContract,
) -> tuple[EntityResolutionContract | None, CompiledSourceIdentityContract]:
    """The active contract, and ``desired`` reconciled against it.

    Returned together because the namespace policy carried forward depends on
    the version read, so a re-read under the lock must recompute it rather than
    reuse what the unlocked read produced.
    """

    current = _active_contract(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=desired.entity_type_name,
    )
    if current is None:
        return None, desired
    resolved = preserve_non_tabular_namespace_policy(current, desired)
    resolved = preserve_declared_composite_keys(current, resolved)
    resolved = preserve_declared_identifier_roles(current, resolved)
    # A provisioning row's gates are compiled defaults, not operator policy.
    if not _is_provisioning_row(current):
        resolved = preserve_operator_activation_gates(current, resolved)
    return current, resolved


def _compile_current_source_contract(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    mappings: list[TabularOntologyMapping] | None = None,
) -> CompiledSourceIdentityContract | None:
    compiled: list[CompiledSourceIdentityContract] = []
    for mapping in mappings or _active_source_mappings(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=entity_type_name,
    ):
        contract = compile_tabular_source_identity_contract(
            mapping_config=dict(mapping.mapping_config or {}),
            mapping_id=mapping.id,
            datatable_id=mapping.datatable_id,
            schema_fingerprint=mapping.schema_fingerprint,
        )
        if contract is not None:
            compiled.append(contract)
    if not compiled:
        return None
    return _aggregate_source_contracts(compiled)


def _active_source_mappings(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
) -> list[TabularOntologyMapping]:
    stmt = (
        select(TabularOntologyMapping)
        .where(col(TabularOntologyMapping.project_id) == project_id)
        .where(col(TabularOntologyMapping.status) == "active")
        .where(
            TabularOntologyMapping.mapping_config["entity_type"].astext
            == _normalize_key(entity_type_name)
        )
        .order_by(
            col(TabularOntologyMapping.approved_at).asc(),
            col(TabularOntologyMapping.id).asc(),
        )
    )
    if tenant_id is None:
        stmt = stmt.where(col(TabularOntologyMapping.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(TabularOntologyMapping.tenant_id) == tenant_id)
    return list(session.exec(stmt))


def _aggregate_source_contracts(
    contracts: list[CompiledSourceIdentityContract],
) -> CompiledSourceIdentityContract:
    first = contracts[0]
    role_config: dict[str, Any] = {}
    composite_key_config: dict[str, Any] = {}
    activation_gate_config: dict[str, Any] = {}
    fragments: list[dict[str, Any]] = []
    for contract in contracts:
        if contract.entity_type_name != first.entity_type_name:
            raise InvalidResolutionContractError(
                "cannot aggregate source contracts for different entity types"
            )
        role_config = merge_identifier_roles(role_config, contract.identifier_role_config)
        composite_key_config = merge_composite_keys(
            composite_key_config,
            contract.composite_key_config,
        )
        activation_gate_config = (
            contract.activation_gate_config
            if not activation_gate_config
            else merge_activation_gates(activation_gate_config, contract.activation_gate_config)
        )
        fragments.append(
            {
                **contract.metadata_json,
                "identifier_role_config": contract.identifier_role_config,
                "composite_key_config": contract.composite_key_config,
                "activation_gate_config": contract.activation_gate_config,
            }
        )
    return CompiledSourceIdentityContract(
        entity_type_name=first.entity_type_name,
        strategy=_aggregate_strategy(contracts),
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
        identifier_role_config=role_config,
        composite_key_config=composite_key_config,
        activation_gate_config=activation_gate_config,
        metadata_json={
            "source_defined": True,
            "source_definition_kind": "tabular_mapping",
            "source_definition_version": 1,
            "source_definition_fragments": fragments,
        },
    )


def _aggregate_strategy(contracts: list[CompiledSourceIdentityContract]) -> str:
    if any(contract.strategy == RESOLUTION_STRATEGY_DETERMINISTIC_ONLY for contract in contracts):
        return RESOLUTION_STRATEGY_DETERMINISTIC_ONLY
    return contracts[0].strategy


def _is_provisioning_row(current: EntityResolutionContract) -> bool:
    """True when the row carries no operator-authored policy to preserve.

    Auto-provisioned default contracts are stamped ``default_contract`` in
    metadata (see ``contracts_defaults``); a row without that flag was authored
    through the admin surface -- including a deliberate ``strategy="disabled"``
    -- and its policy must survive source syncs.
    """
    return bool((current.metadata_json or {}).get("default_contract"))


def _supersede_with_source_defined_contract(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    current: EntityResolutionContract | None,
    desired: CompiledSourceIdentityContract,
    actor_id: uuid.UUID | None,
) -> EntityResolutionContract:
    """Mint the next version from the compiled source definition.

    Through the shared supersede path, so every column the source definition
    does not itself state is copied from the version being superseded by
    reflection over the mapper. A tabular mapping declares identifiers,
    strategy, and gates; it says nothing about approved name rules, and this
    sync re-runs on every materialization -- so a hand-built row meant one
    re-materialization destroyed a whole review.

    The source definition owns only identity: namespaces, roles, composite
    keys, activation gates. Resolution policy -- strategy, blocking and
    comparison configs, QA sampling, survivorship, review flow -- belongs to
    the operator, so when a contract already exists those fields are carried
    forward untouched. Stating them here with compiled defaults meant every
    re-materialization silently downgraded a judge-reviewed probabilistic
    contract back to bare deterministic. Only the first version, where there
    is no operator policy to preserve, takes the compiled defaults.

    Imported inside the function because ``contract_admin`` imports the
    identity-resolution package surface, which reaches this module.
    """

    from backend.modules.ontology.identity_resolution.contract_admin import (
        supersede_contract,
    )

    if current is None or _is_provisioning_row(current):
        policy_overrides: dict[str, Any] = {
            "strategy": desired.strategy,
            "splink_blocking_config": {},
            "splink_comparison_config": {},
            "cannot_link_rules": [],
            "survivorship_policy": {"keeper_order": ["mention_count_desc", "created_at_asc"]},
            "candidate_storage_policy": dict(DEFAULT_CANDIDATE_STORAGE_POLICY),
            "qa_sample_size": 0,
            "cluster_validation_policy": {
                **dict(DEFAULT_CLUSTER_VALIDATION_POLICY),
                "require_no_hard_identifier_conflicts": True,
            },
            "metadata_json": metadata_with_resolution_profile(
                desired.metadata_json,
                resolution_profile=RESOLUTION_PROFILE_STRUCTURED_DETERMINISTIC,
            ),
        }
    else:
        # Carry the operator's policy; the hard-identifier conflict guard is
        # non-negotiable for source-defined identity, so it is re-asserted on
        # top of whatever cluster policy is in force.
        # metadata_json holds operator adjudication knobs (application_policy,
        # learned_scorer_threshold_policy) alongside source fragments: merge
        # with desired winning so source-owned keys (and the
        # preserved_namespace_policy stamp) update while operator keys survive.
        policy_overrides = {
            "cluster_validation_policy": {
                **(current.cluster_validation_policy or dict(DEFAULT_CLUSTER_VALIDATION_POLICY)),
                "require_no_hard_identifier_conflicts": True,
            },
            "metadata_json": metadata_with_resolution_profile(
                {**(current.metadata_json or {}), **desired.metadata_json},
                resolution_profile=resolution_profile_from_metadata(
                    current.metadata_json, strategy=current.strategy
                ),
            ),
        }

    return supersede_contract(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=desired.entity_type_name,
        current=current,
        hard_identifier_namespaces=desired.hard_identifier_namespaces,
        weak_identifier_namespaces=desired.weak_identifier_namespaces,
        identifier_role_config=desired.identifier_role_config,
        composite_key_config=desired.composite_key_config,
        activation_gate_config=desired.activation_gate_config,
        created_by=actor_id,
        updated_by=actor_id,
        preserve_model_delegation=True,
        **policy_overrides,
    )


def _contract_matches(
    current: EntityResolutionContract,
    desired: CompiledSourceIdentityContract,
) -> bool:
    # Strategy is operator-owned (see _supersede_with_source_defined_contract):
    # comparing it would re-supersede an operator-upgraded contract on every
    # materialization. Only source-owned identity fields participate. The one
    # exception is an auto-provisioned row whose compiled strategy differs --
    # belt-and-braces, since a disabled default also has an empty
    # activation_gate_config and mismatches below anyway.
    if _is_provisioning_row(current) and current.strategy != desired.strategy:
        return False
    return (
        (current.hard_identifier_namespaces or []) == desired.hard_identifier_namespaces
        and (current.weak_identifier_namespaces or []) == desired.weak_identifier_namespaces
        and (current.identifier_role_config or {}) == desired.identifier_role_config
        and same_composite_keys(current.composite_key_config, desired.composite_key_config)
        and (current.activation_gate_config or {}) == desired.activation_gate_config
    )


def _active_contract(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
) -> EntityResolutionContract | None:
    stmt = (
        select(EntityResolutionContract)
        .where(col(EntityResolutionContract.project_id) == project_id)
        .where(col(EntityResolutionContract.entity_type_name) == entity_type_name)
        .where(col(EntityResolutionContract.enabled).is_(True))
        .order_by(
            col(EntityResolutionContract.version).desc(),
            col(EntityResolutionContract.id).desc(),
        )
    )
    if tenant_id is None:
        stmt = stmt.where(col(EntityResolutionContract.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityResolutionContract.tenant_id) == tenant_id)
    return session.exec(stmt.limit(1)).one_or_none()
