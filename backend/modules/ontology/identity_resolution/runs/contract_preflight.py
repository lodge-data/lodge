"""Contract resolution, validation, and engine selection for resolution runs."""

from __future__ import annotations

import uuid
from collections.abc import Callable

from sqlmodel import Session

from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
    RESOLUTION_STRATEGY_DISABLED,
    RESOLUTION_STRATEGY_PROBABILISTIC_AUTO,
    RESOLUTION_STRATEGY_QA_SAMPLE,
    EntityResolutionContract,
)
from backend.modules.ontology.identity_resolution.candidates.pair_review import (
    reviews_every_pair,
)
from backend.modules.ontology.identity_resolution.candidates.probabilistic_fs import (
    BinaryFSConfig,
)
from backend.modules.ontology.identity_resolution.candidates.scoring_backends import (
    RESOLUTION_ENGINE_DETERMINISTIC_SQL,
    RESOLUTION_ENGINE_HUMAN_REVIEW,
    RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER,
    RESOLUTION_ENGINE_LLM_JUDGE,
    adjudicator_available,
    learned_scorer_model_path,
    learned_scorer_remote_url,
)
from backend.modules.ontology.identity_resolution.common import (
    _active_contract,
    _verify_contract_scope,
)
from backend.modules.ontology.identity_resolution.contract_policy_identity import (
    adjudication_policy_fingerprint,
)
from backend.modules.ontology.identity_resolution.contracts import (
    ensure_resolution_contract,
    validate_resolution_contract,
)
from backend.modules.ontology.identity_resolution.related_entity_types import (
    require_defined_related_entity_types,
)
from backend.modules.ontology.identity_resolution.scoring_models import resolution_scorer_url
from backend.modules.ontology.identity_resolution.types import InvalidResolutionContractError


def validated_resolution_contract(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    contract_id: uuid.UUID | None = None,
    entity_type_name: str | None = None,
    actor_id: uuid.UUID | None = None,
    adjudicator_check: Callable[[Session], bool] = adjudicator_available,
    legacy_scorer_url: Callable[[], str | None] = learned_scorer_remote_url,
) -> tuple[EntityResolutionContract, str]:
    """Resolve, scope-check, and validate the contract for one resolution run."""

    contract = (
        session.get(EntityResolutionContract, contract_id) if contract_id is not None else None
    )
    if contract is None:
        if entity_type_name is None:
            raise InvalidResolutionContractError("contract_id or entity_type_name is required")
        contract = ensure_resolution_contract(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            entity_type_name=entity_type_name,
            actor_id=actor_id,
        )
    _verify_contract_in_force(session, contract, tenant_id=tenant_id, project_id=project_id)
    validate_resolution_contract(
        entity_type_name=contract.entity_type_name,
        hard_identifier_namespaces=contract.hard_identifier_namespaces or [],
        weak_identifier_namespaces=contract.weak_identifier_namespaces or [],
        strategy=contract.strategy,
        qa_sample_size=contract.qa_sample_size,
        auto_apply_confidence=contract.auto_apply_confidence,
        review_mode=contract.review_mode,
        identifier_role_config=contract.identifier_role_config or {},
        composite_key_config=contract.composite_key_config or {},
        activation_gate_config=contract.activation_gate_config or {},
    )
    require_defined_related_entity_types(
        session, project_id=project_id, composite_key_config=contract.composite_key_config
    )
    uses_probabilistic_scoring = contract.strategy in {
        RESOLUTION_STRATEGY_PROBABILISTIC_AUTO,
        RESOLUTION_STRATEGY_QA_SAMPLE,
    }
    try:
        review_every_pair = reviews_every_pair(contract.metadata_json)
    except ValueError as exc:
        raise InvalidResolutionContractError(str(exc)) from exc
    if uses_probabilistic_scoring and review_every_pair:
        # Blocking finds the candidates and a person decides every one, so the
        # run needs no M3, no LLM judge and no binary-entity acknowledgement.
        return contract, RESOLUTION_ENGINE_HUMAN_REVIEW
    if uses_probabilistic_scoring:
        # FS decides only its confident tails. Every pair it leaves undecided
        # goes to M3 or the LLM judge below, whatever ``review_mode`` says;
        # people get those pairs only when neither adjudicator exists.
        _validate_binary_fs_config(contract)
    try:
        remote_scorer_url = resolution_scorer_url(
            session,
            project_id=project_id,
            metadata=contract.metadata_json or {},
        )
    except ValueError as exc:
        raise InvalidResolutionContractError(str(exc)) from exc
    if (contract.metadata_json or {}).get(
        "resolution_scoring_method"
    ) == "configured_model" and not remote_scorer_url:
        raise InvalidResolutionContractError(
            "The configured Model Workspace deployment is unavailable"
        )
    remote_scorer_url = remote_scorer_url or legacy_scorer_url()
    if uses_probabilistic_scoring and learned_scorer_model_path(contract) and not remote_scorer_url:
        raise InvalidResolutionContractError(
            "Entity resolution contract pins an M3 model but the worker has no learned scorer "
            "endpoint. Deploy the pinned Model Asset; refusing to fall back to the LLM judge."
        )
    if (
        uses_probabilistic_scoring
        and not remote_scorer_url
        and not _adjudicator_in_tenant(adjudicator_check, session, tenant_id)
    ):
        # Nothing can adjudicate, so the run falls back to people instead of
        # refusing: blocking still finds the candidates and every pair it would
        # have scored lands in review. Pinned models above are still refused --
        # an operator chose that model, and substituting would break the pin.
        return contract, RESOLUTION_ENGINE_HUMAN_REVIEW
    return contract, resolution_engine(contract, remote_scorer_url=remote_scorer_url)


def _verify_contract_in_force(
    session: Session,
    contract: EntityResolutionContract,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> None:
    """Scope-check ``contract``, tolerating a policy-equivalent supersede.

    A run pins its contract when it is requested and re-reads it at the start
    of every fixpoint pass, which can be hours later. Meanwhile a source sync or
    an operator save may mint a new version, disabling the pinned row. When the
    version now in force fingerprints the same as the pinned one, the run is
    still executing exactly the policy in force, so it keeps executing the
    pinned row: its pass runs, decisions and cycle-root checks all stay on one
    contract id, and ``policy_equivalent_contract_ids`` already treats that id's
    decisions as the successor's. A supersede that changed the policy stops the
    run, because the rest of its passes would apply a policy nobody holds.
    """

    superseded_in_scope = (
        not contract.enabled
        and contract.project_id == project_id
        and contract.tenant_id == tenant_id
    )
    in_force = (
        _active_contract(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            entity_type_name=contract.entity_type_name,
        )
        if superseded_in_scope
        else None
    )
    if in_force is None:
        _verify_contract_scope(contract, tenant_id=tenant_id, project_id=project_id)
        return
    if adjudication_policy_fingerprint(in_force) != adjudication_policy_fingerprint(contract):
        raise InvalidResolutionContractError(
            f"resolution contract version {contract.version} was superseded by version "
            f"{in_force.version} with a different policy; start a new run on the "
            "current contract"
        )


def _adjudicator_in_tenant(
    adjudicator_check: Callable[[Session], bool],
    session: Session,
    tenant_id: uuid.UUID | None,
) -> bool:
    """Ask in the run's tenant scope, which is where the judge will run.

    A worker carries no ambient tenant, and the judge's model resolution
    honors the tenant's included-plan model.
    """

    with tenant_scope(tenant_id):
        return adjudicator_check(session)


def _validate_binary_fs_config(contract: EntityResolutionContract) -> None:
    try:
        BinaryFSConfig.from_contract_metadata(contract.metadata_json)
    except ValueError as exc:
        raise InvalidResolutionContractError(str(exc)) from exc


def resolution_engine(
    contract: EntityResolutionContract,
    *,
    remote_scorer_url: str | None = None,
) -> str:
    if contract.strategy in {RESOLUTION_STRATEGY_DETERMINISTIC_ONLY, RESOLUTION_STRATEGY_DISABLED}:
        return RESOLUTION_ENGINE_DETERMINISTIC_SQL
    return (
        RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER
        if remote_scorer_url or learned_scorer_remote_url()
        else RESOLUTION_ENGINE_LLM_JUDGE
    )


__all__ = ["resolution_engine", "validated_resolution_contract"]
