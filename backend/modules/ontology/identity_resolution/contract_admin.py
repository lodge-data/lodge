"""Create/supersede entity-resolution contracts as a service operation.

Extracted from the admin route so the agent's ontology control and the
REST API author contracts through one code path: profile/gate
normalization, full contract validation, the semantic-blocking-lane
guarantee, versioning, and supersede-on-create behave identically for
both callers.
"""

from __future__ import annotations

import copy
import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import exact_branch_scope_clause
from backend.core.ontology.branch_visibility import is_main_owned
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_STRATEGY_PROBABILISTIC_AUTO,
    REVIEW_MODE_MANUAL,
    EntityResolutionContract,
)
from backend.modules.ontology.identity_resolution import (
    DEFAULT_CANDIDATE_STORAGE_POLICY,
    DEFAULT_CLUSTER_VALIDATION_POLICY,
    InvalidResolutionContractError,
    default_activation_gate_config_for_strategy,
    default_resolution_profile_for_strategy,
    metadata_with_resolution_profile,
    normalize_resolution_profile,
    resolution_profile_from_metadata,
    seed_identity_namespaces,
    validate_blocking_config,
    validate_resolution_contract,
)
from backend.modules.ontology.identity_resolution.candidates.property_conflicts import (
    validate_property_conflict_rules,
)
from backend.modules.ontology.identity_resolution.common import (
    lock_resolution_contract_lineage,
)
from backend.modules.ontology.identity_resolution.contract_delegations import (
    stamp_contract_model_delegation,
)
from backend.modules.ontology.identity_resolution.contract_identity_namespaces import (
    ensure_configured_identity_namespaces,
)
from backend.modules.ontology.identity_resolution.contract_policy_columns import (
    carried_contract_values,
)
from backend.modules.ontology.identity_resolution.contracts_blocking import (
    ensure_semantic_blocking_lane,
)
from backend.modules.ontology.identity_resolution.related_entity_types import (
    require_defined_related_entity_types,
)
from backend.modules.ontology.identity_resolution.scoring_models import (
    validate_resolution_model_selection,
)


def next_contract_version(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
) -> int:
    stmt = select(func.max(col(EntityResolutionContract.version))).where(
        col(EntityResolutionContract.project_id) == project_id,
        col(EntityResolutionContract.entity_type_name) == entity_type_name,
    )
    if tenant_id is None:
        stmt = stmt.where(col(EntityResolutionContract.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityResolutionContract.tenant_id) == tenant_id)
    value = session.exec(stmt).one()
    return int(value or 0) + 1


def active_contract_for_type(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
) -> EntityResolutionContract | None:
    """The version currently in force, i.e. the one a supersede carries forward.

    Deliberately NOT ``exact_branch_scope_clause``: this mirrors the read
    the resolution lane performs, where the ambient overlay plus
    ``version DESC`` returns the branch's copy if one exists and Main's
    otherwise. Filtering to the exact scope would mean the FIRST edit
    made inside a branch silently dropped every policy value, and every
    name rule, approved on Main.
    """

    stmt = (
        select(EntityResolutionContract)
        .where(col(EntityResolutionContract.project_id) == project_id)
        .where(col(EntityResolutionContract.entity_type_name) == entity_type_name)
        .where(col(EntityResolutionContract.enabled).is_(True))
        .order_by(col(EntityResolutionContract.version).desc())
    )
    if tenant_id is None:
        stmt = stmt.where(col(EntityResolutionContract.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityResolutionContract.tenant_id) == tenant_id)
    return session.exec(stmt).first()


def disable_active_contracts(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
) -> None:
    stmt = select(EntityResolutionContract).where(
        col(EntityResolutionContract.project_id) == project_id,
        col(EntityResolutionContract.entity_type_name) == entity_type_name,
        col(EntityResolutionContract.enabled).is_(True),
        # Only this scope's contracts. Unfiltered, creating a contract from
        # inside a branch picks up Main's active contract and tries to
        # supersede it, which the write guard refuses. A branch supersedes its
        # own lineage and leaves Main alone until merge; the new version still
        # outranks Main's in the ``version DESC`` read because
        # ``next_contract_version`` numbers across scopes.
        exact_branch_scope_clause(EntityResolutionContract),
    )
    if tenant_id is None:
        stmt = stmt.where(col(EntityResolutionContract.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityResolutionContract.tenant_id) == tenant_id)
    for row in session.exec(stmt):
        row.enabled = False
        session.add(row)


def main_base_version(current: EntityResolutionContract | None) -> int | None:
    """The Main version a successor of ``current`` descends from.

    Superseding a Main-owned row makes that row the ancestor. Superseding a
    branch-owned row keeps the ancestor the branch lineage already recorded:
    the branch's second edit still descends from the Main version its first
    edit was authored against, not from its own predecessor. ``None`` means the
    lineage started with no Main contract for the type.
    """

    if current is None:
        return None
    if is_main_owned(current):
        return current.version
    return current.main_base_version


def supersede_contract(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    current: EntityResolutionContract | None,
    preserve_model_delegation: bool = False,
    authority_sources: Sequence[EntityResolutionContract] | None = None,
    **overrides: Any,
) -> EntityResolutionContract:
    """Disable this scope's active lineage and mint the next enabled version.

    The successor starts as a copy of ``current`` and takes ``overrides`` on
    top, so a caller states only what it is changing. Anything it does not
    state is carried forward rather than reset to a model default: contract
    versions are pinned by runs, and a strategy edit silently reverting
    ``review_mode`` or destroying an approved name rule is a policy change
    nobody asked for.

    ``current`` is the version in force for the caller's scope, read with the
    ambient branch overlay (see ``active_contract_for_type``), while the
    supersede itself is exact-scope: a branch disables only its own lineage and
    leaves Main's row alone until merge. Pass ``current=None`` when authoring
    the first version for a type. Caller commits.

    ``main_base_version`` is stamped here and is never taken from ``overrides``:
    it names the Main version this lineage descends from, which is what branch
    merge checks before it lets a branch's policy replace Main's. A caller able
    to set it could forge that ancestry and revert a Main-side policy edit.
    """

    # Every writer passes through here, and most do not lock for themselves --
    # the name-rule store, branch promotion and the admin PATCH all read then
    # supersede directly. This is what stops any of them reaching the INSERT
    # holding a ``max(version)`` another transaction has already consumed.
    lock_resolution_contract_lineage(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=entity_type_name,
    )
    values: dict[str, Any] = carried_contract_values(current) if current is not None else {}
    values.update(overrides)

    # Namespace registration and the contract version are one transaction.  A
    # PATCH, source-definition refresh, name-rule edit, default refresh, or
    # branch promotion must not be able to mint a contract that the claim
    # worker cannot execute.  Do this before disabling the current version so
    # an invalid property-backed namespace leaves the existing contract intact.
    # Built-in namespaces are global policy shared by every tenant; custom
    # property namespaces below remain tenant-scoped to the successor.
    seed_identity_namespaces(session, tenant_id=None)
    ensure_configured_identity_namespaces(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=entity_type_name,
        namespace_names=[
            *(values.get("hard_identifier_namespaces") or []),
            *(values.get("weak_identifier_namespaces") or []),
        ],
    )

    version = next_contract_version(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=entity_type_name,
    )
    disable_active_contracts(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=entity_type_name,
    )
    # The UPDATEs land before the INSERT rather than in flush order.
    session.flush()

    values.update(
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=entity_type_name,
        version=version,
        enabled=True,
        main_base_version=main_base_version(current),
    )
    successor = EntityResolutionContract(**values)
    session.add(successor)
    session.flush()
    stamp_contract_model_delegation(
        session,
        successor,
        current=current,
        preserve=preserve_model_delegation,
        authority_sources=authority_sources,
    )
    session.add(successor)
    session.flush()
    return successor


def create_resolution_contract(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    strategy: str | None = None,
    resolution_profile: str | None = None,
    hard_identifier_namespaces: list[str] | None = None,
    weak_identifier_namespaces: list[str] | None = None,
    identifier_role_config: dict[str, Any] | None = None,
    composite_key_config: dict[str, Any] | None = None,
    splink_blocking_config: dict[str, Any] | None = None,
    splink_blocking_overrides: dict[str, Any] | None = None,
    splink_comparison_config: dict[str, Any] | None = None,
    cannot_link_rules: list[dict[str, Any]] | None = None,
    survivorship_policy: dict[str, Any] | None = None,
    candidate_storage_policy: dict[str, Any] | None = None,
    qa_sample_size: int | None = None,
    auto_apply_confidence: float | None = None,
    review_mode: str | None = None,
    activation_gate_config: dict[str, Any] | None = None,
    cluster_validation_policy: dict[str, Any] | None = None,
    metadata_json: dict[str, Any] | None = None,
    name_rules: list[dict[str, Any]] | None = None,
    actor_id: uuid.UUID | None = None,
) -> EntityResolutionContract:
    """Validate and persist a new ACTIVE contract version for the type.

    Existing active contracts for the type are disabled (supersede
    semantics). Raises ``InvalidResolutionContractError`` on any invalid
    input; the message names the offending field. Caller commits.

    EVERY policy argument is optional and ``None`` means NOT STATED, never
    "reset this". One rule decides what a not-stated field becomes:

    * not stated, and a contract for the type is already in force -> the value
      is CARRIED FORWARD from the version being superseded;
    * not stated, and there is no predecessor -> the value is this module's
      default for a genuinely new contract (``probabilistic_auto``, review mode
      ``manual``, auto-apply ``0.0``, ``qa_sample_size`` 200, empty identifier
      namespaces and rule lists, and the default candidate-storage and
      cluster-validation policies).

    That rule exists because a caller states only what it is changing.
    Defaulting the rest destroyed policy nobody asked to change: an agent
    tuning one blocking knob reset review mode to manual, auto-apply to 0.0,
    and wiped the configured identifier namespaces, and an earlier version of
    the same bug destroyed an entire approved name-rule review. Clearing a
    field is still possible -- state it explicitly as ``[]``, ``{}`` or the
    value you want.

    ``splink_blocking_overrides`` is the one merge-shaped argument: the keys in
    it are applied ON TOP of the blocking config in force, leaving every other
    key alone. It exists for callers that may author only part of that config
    (the agent tool, which may not choose the embedding endpoint or the
    credential that travels with it) and it composes with, rather than
    replaces, a stated ``splink_blocking_config``.
    """
    normalized_name = entity_type_name.strip().lower()
    # Read the version in force FIRST: it supplies every field the caller did
    # not state, so nothing below may fall back to a model default while a
    # predecessor exists.
    current = active_contract_for_type(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=normalized_name,
    )

    def carried(attribute: str, default: Any) -> Any:
        return default if current is None else copy.deepcopy(getattr(current, attribute))

    strategy = (
        strategy
        if strategy is not None
        else carried("strategy", RESOLUTION_STRATEGY_PROBABILISTIC_AUTO)
    )
    qa_sample_size = (
        qa_sample_size if qa_sample_size is not None else carried("qa_sample_size", 200)
    )
    auto_apply_confidence = (
        auto_apply_confidence
        if auto_apply_confidence is not None
        else carried("auto_apply_confidence", 0.0)
    )
    review_mode = (
        review_mode if review_mode is not None else carried("review_mode", REVIEW_MODE_MANUAL)
    )
    profile = normalize_resolution_profile(
        resolution_profile
        if resolution_profile is not None
        else (
            resolution_profile_from_metadata(current.metadata_json, strategy=current.strategy)
            if current is not None
            else default_resolution_profile_for_strategy(strategy)
        )
    )
    gate_config = default_activation_gate_config_for_strategy(
        strategy,
        activation_gate_config
        if activation_gate_config is not None
        else carried("activation_gate_config", {}),
    )
    hard, weak, role_config, composite_config = validate_resolution_contract(
        entity_type_name=entity_type_name,
        hard_identifier_namespaces=list(
            hard_identifier_namespaces
            if hard_identifier_namespaces is not None
            else carried("hard_identifier_namespaces", [])
        ),
        weak_identifier_namespaces=list(
            weak_identifier_namespaces
            if weak_identifier_namespaces is not None
            else carried("weak_identifier_namespaces", [])
        ),
        strategy=strategy,
        qa_sample_size=qa_sample_size,
        auto_apply_confidence=auto_apply_confidence,
        review_mode=review_mode,
        identifier_role_config=dict(
            identifier_role_config
            if identifier_role_config is not None
            else carried("identifier_role_config", {})
        ),
        composite_key_config=dict(
            composite_key_config
            if composite_key_config is not None
            else carried("composite_key_config", {})
        ),
        activation_gate_config=gate_config,
    )
    require_defined_related_entity_types(
        session, project_id=project_id, composite_key_config=composite_config
    )
    # Never persist a silently-degraded SQL-only blocking config:
    # candidate-generating contracts get the embedding_ann lane injected
    # from the deployment's embedder, or are rejected.
    blocking_config = ensure_semantic_blocking_lane(
        session,
        project_id=project_id,
        strategy=strategy,
        blocking_config={
            **dict(
                splink_blocking_config
                if splink_blocking_config is not None
                else carried("splink_blocking_config", {})
            ),
            **dict(splink_blocking_overrides or {}),
        },
    )
    validate_blocking_config(blocking_config)
    conflict_rules = list(
        cannot_link_rules if cannot_link_rules is not None else carried("cannot_link_rules", [])
    )
    validate_property_conflict_rules(conflict_rules)
    contract_metadata = metadata_with_resolution_profile(
        dict(metadata_json if metadata_json is not None else carried("metadata_json", {})),
        resolution_profile=profile,
    )
    try:
        validate_resolution_model_selection(
            session,
            project_id=project_id,
            metadata=contract_metadata,
        )
    except ValueError as exc:
        raise InvalidResolutionContractError(str(exc)) from exc
    rule_override: dict[str, Any] = {} if name_rules is None else {"name_rules": list(name_rules)}
    row = supersede_contract(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=normalized_name,
        current=current,
        strategy=strategy,
        hard_identifier_namespaces=hard,
        weak_identifier_namespaces=weak,
        identifier_role_config=role_config,
        composite_key_config=composite_config,
        splink_blocking_config=blocking_config,
        splink_comparison_config=dict(
            splink_comparison_config
            if splink_comparison_config is not None
            else carried("splink_comparison_config", {})
        ),
        cannot_link_rules=conflict_rules,
        survivorship_policy=dict(
            survivorship_policy
            if survivorship_policy is not None
            else carried("survivorship_policy", {})
        ),
        candidate_storage_policy=dict(
            candidate_storage_policy
            if candidate_storage_policy is not None
            else carried("candidate_storage_policy", DEFAULT_CANDIDATE_STORAGE_POLICY)
        ),
        qa_sample_size=qa_sample_size,
        auto_apply_confidence=auto_apply_confidence,
        review_mode=review_mode,
        activation_gate_config=gate_config,
        cluster_validation_policy=dict(
            cluster_validation_policy
            if cluster_validation_policy is not None
            else carried("cluster_validation_policy", DEFAULT_CLUSTER_VALIDATION_POLICY)
        ),
        metadata_json=contract_metadata,
        # Omitted entirely when the caller passed nothing, so the supersede
        # carries the superseded version's rules forward.
        **rule_override,
        created_by=actor_id,
        updated_by=actor_id,
    )
    return row


__all__ = [
    "active_contract_for_type",
    "carried_contract_values",
    "main_base_version",
    "create_resolution_contract",
    "disable_active_contracts",
    "next_contract_version",
    "supersede_contract",
]
