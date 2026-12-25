"""Shape validation for resolution contract field combinations."""

from __future__ import annotations

from typing import Iterable

from backend.models.knowledge.identity_resolution import (
    RESOLUTION_STRATEGIES,
    RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
    RESOLUTION_STRATEGY_DISABLED,
    RESOLUTION_STRATEGY_PROBABILISTIC_AUTO,
    REVIEW_MODE_MANUAL,
    REVIEW_MODES,
)
from backend.modules.ontology.identity_resolution.types import (
    DEFAULT_SHARED_IDENTIFIER_UNSAFE_ENTITY_TYPES,
    IDENTIFIER_ROLE_ENTITY_UNIQUE,
    IDENTIFIER_ROLE_WEAK_SIGNAL,
    InvalidResolutionContractError,
    _dedupe_namespace_list,
    _normalize_key,
    composite_key_error,
    entity_unique_composite_key_specs,
    entity_unique_identifier_namespaces,
    identifier_roles_for_contract,
    normalize_composite_key_config,
    normalize_identifier_role_config,
    related_entity_relationship,
)


def validate_resolution_contract(
    *,
    entity_type_name: str,
    hard_identifier_namespaces: Iterable[str],
    weak_identifier_namespaces: Iterable[str],
    strategy: str = RESOLUTION_STRATEGY_PROBABILISTIC_AUTO,
    qa_sample_size: int = 200,
    auto_apply_confidence: float = 0.0,
    review_mode: str = REVIEW_MODE_MANUAL,
    identifier_role_config: dict | None = None,
    composite_key_config: dict | None = None,
    activation_gate_config: dict | None = None,
) -> tuple[list[str], list[str], dict, dict]:
    # "*" is the project-wide / document-default wildcard contract; keep it verbatim.
    # _normalize_key would otherwise reduce "*" to "" and reject the default.
    entity_type_name = "*" if entity_type_name.strip() == "*" else _normalize_key(entity_type_name)
    if not entity_type_name:
        raise InvalidResolutionContractError("entity_type_name is required")
    if strategy not in RESOLUTION_STRATEGIES:
        raise InvalidResolutionContractError(f"unknown resolution strategy: {strategy!r}")
    if qa_sample_size < 0:
        raise InvalidResolutionContractError("qa_sample_size must be non-negative")
    if not 0.0 <= auto_apply_confidence <= 1.0:
        raise InvalidResolutionContractError("auto_apply_confidence must be in [0, 1]")
    if review_mode not in REVIEW_MODES:
        raise InvalidResolutionContractError(f"unknown review_mode: {review_mode!r}")
    if activation_gate_config is not None:
        _validate_activation_gate_config(
            strategy=strategy,
            activation_gate_config=activation_gate_config,
        )
    hard = _dedupe_namespace_list(hard_identifier_namespaces)
    weak = _dedupe_namespace_list(weak_identifier_namespaces)
    roles = normalize_identifier_role_config(identifier_role_config)
    composite = normalize_composite_key_config(composite_key_config)
    if entity_type_name == "*" and any(
        related_entity_relationship(spec) for spec in composite.get("keys", [])
    ):
        # Records of different types routinely link to one thing (an invoice and
        # an agreement to a customer), so a shared link says nothing across types.
        raise InvalidResolutionContractError(
            "a related_entity component needs a contract for one entity type, not the "
            "wildcard contract"
        )
    role_shape = _ContractShape(
        hard_identifier_namespaces=hard,
        weak_identifier_namespaces=weak,
        identifier_role_config=roles,
        composite_key_config=composite,
    )
    role_map = identifier_roles_for_contract(role_shape)
    for namespace in hard:
        if role_map.get(namespace) != IDENTIFIER_ROLE_ENTITY_UNIQUE:
            raise InvalidResolutionContractError(
                f"hard namespace {namespace!r} conflicts with identifier_role_config"
            )
    for namespace in weak:
        if role_map.get(namespace) != IDENTIFIER_ROLE_WEAK_SIGNAL:
            raise InvalidResolutionContractError(
                f"weak namespace {namespace!r} conflicts with identifier_role_config"
            )
    if strategy == RESOLUTION_STRATEGY_DISABLED and (hard or weak):
        raise InvalidResolutionContractError(
            "disabled contracts cannot declare hard or weak identifier namespaces"
        )
    if strategy == RESOLUTION_STRATEGY_DISABLED and any(
        role in {IDENTIFIER_ROLE_ENTITY_UNIQUE, IDENTIFIER_ROLE_WEAK_SIGNAL}
        for role in role_map.values()
    ):
        raise InvalidResolutionContractError(
            "disabled contracts cannot declare operational identifier roles"
        )
    if strategy == RESOLUTION_STRATEGY_DISABLED and entity_unique_composite_key_specs(role_shape):
        raise InvalidResolutionContractError(
            "disabled contracts cannot declare entity-unique composite keys"
        )
    if (
        entity_type_name.startswith("derived_")
        or entity_type_name in DEFAULT_SHARED_IDENTIFIER_UNSAFE_ENTITY_TYPES
    ) and strategy != RESOLUTION_STRATEGY_DISABLED:
        if strategy != RESOLUTION_STRATEGY_DETERMINISTIC_ONLY:
            raise composite_key_error(
                f"{entity_type_name} is a row/fact entity type; use disabled or "
                "deterministic_only with source-defined composite keys"
            )
        if hard or weak:
            raise InvalidResolutionContractError(
                f"{entity_type_name} is a row/fact entity type; identifier namespaces "
                "must be declared as roles/composite components, not hard or weak lists"
            )
        if any(role == IDENTIFIER_ROLE_ENTITY_UNIQUE for role in role_map.values()):
            raise composite_key_error(
                f"{entity_type_name} is a row/fact entity type; use composite keys, "
                "not entity-unique identifier roles"
            )
        if not entity_unique_composite_key_specs(role_shape):
            raise composite_key_error(
                f"{entity_type_name} is a row/fact entity type; deterministic resolution "
                "requires an entity-unique composite key"
            )
    overlap = set(hard).intersection(weak)
    if overlap:
        raise InvalidResolutionContractError(
            f"namespaces cannot be both hard and weak: {sorted(overlap)!r}"
        )
    if (
        strategy == RESOLUTION_STRATEGY_DETERMINISTIC_ONLY
        and not hard
        and not entity_unique_identifier_namespaces(role_shape)
        and not entity_unique_composite_key_specs(role_shape)
    ):
        raise composite_key_error(
            "deterministic_only contracts require a hard identifier namespace or "
            "an entity-unique composite key"
        )
    return hard, weak, roles, composite


def default_activation_gate_config_for_strategy(
    strategy: str,
    activation_gate_config: dict | None = None,
) -> dict:
    """Return the canonical default activation gate for a resolution strategy."""

    if strategy == RESOLUTION_STRATEGY_DISABLED:
        return {}
    raw = dict(activation_gate_config or {})
    return {
        "enabled": True,
        "fail_on_candidate_truncation": True,
        "max_hard_identifier_conflicts": 0,
        "max_divergent_composite_key_blocks": 0,
        "max_divergent_duplicate_block_size": 25,
        "max_duplicate_block_size": 200,
        # Generation is complete-coverage (auto-sharded batches), so a
        # high pair count is normal at corpus scale and no longer a
        # truncation proxy; fail_on_candidate_truncation carries the real
        # safety. This bound is a runaway-resource backstop only.
        "max_candidate_pairs_considered": 10_000_000,
        **raw,
    }


def _validate_activation_gate_config(
    *,
    strategy: str,
    activation_gate_config: dict,
) -> None:
    if strategy == RESOLUTION_STRATEGY_DISABLED:
        return
    if not activation_gate_config:
        raise InvalidResolutionContractError(
            "non-disabled contracts require activation_gate_config"
        )
    if activation_gate_config.get("enabled") is False:
        raise InvalidResolutionContractError(
            "non-disabled contracts cannot disable activation gates"
        )


class _ContractShape:
    def __init__(
        self,
        *,
        hard_identifier_namespaces: list[str] | None = None,
        weak_identifier_namespaces: list[str] | None = None,
        identifier_role_config: dict | None = None,
        composite_key_config: dict | None = None,
    ) -> None:
        self.hard_identifier_namespaces = hard_identifier_namespaces or []
        self.weak_identifier_namespaces = weak_identifier_namespaces or []
        self.identifier_role_config = identifier_role_config or {}
        self.composite_key_config = composite_key_config or {}
