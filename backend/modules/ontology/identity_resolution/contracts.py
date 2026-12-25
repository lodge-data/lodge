"""Resolution contract defaults, validation, and seeding.

Re-export surface: the implementation lives in ``contracts_blocking``
(blocking-config validation), ``contracts_validation`` (contract shape
validation) and ``contracts_defaults`` (namespace seeding + default
contract creation). Kept as a single import surface because external
callers (services, scripts, tests) import all of these from
``backend.modules.ontology.identity_resolution.contracts``.
"""

from __future__ import annotations

from backend.modules.ontology.identity_resolution.contracts_blocking import (
    validate_blocking_config,
)
from backend.modules.ontology.identity_resolution.contracts_defaults import (
    ensure_default_resolution_contracts_for_project,
    ensure_resolution_contract,
    seed_identity_namespaces,
)
from backend.modules.ontology.identity_resolution.contracts_validation import (
    default_activation_gate_config_for_strategy,
    validate_resolution_contract,
)
from backend.modules.ontology.identity_resolution.types import (
    InvalidResolutionContractError,
)

__all__ = [
    "InvalidResolutionContractError",
    "default_activation_gate_config_for_strategy",
    "ensure_default_resolution_contracts_for_project",
    "ensure_resolution_contract",
    "seed_identity_namespaces",
    "validate_blocking_config",
    "validate_resolution_contract",
]
