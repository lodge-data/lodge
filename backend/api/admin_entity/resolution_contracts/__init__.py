"""Admin entity-resolution contract route facade."""

from __future__ import annotations

from backend.api.admin_entity.resolution_contracts.contracts import (
    EntityResolutionContractCreate,
    EntityResolutionContractRead,
    EntityResolutionContractUpdate,
)
from backend.api.admin_entity.resolution_contracts.create import (
    create_entity_resolution_contract,
)
from backend.api.admin_entity.resolution_contracts.listing import (
    list_entity_resolution_contracts,
)
from backend.api.admin_entity.resolution_contracts.router import router
from backend.api.admin_entity.resolution_contracts.serialization import _contract_to_read
from backend.api.admin_entity.resolution_contracts.update import patch_entity_resolution_contract

__all__ = [
    "EntityResolutionContractCreate",
    "EntityResolutionContractRead",
    "EntityResolutionContractUpdate",
    "_contract_to_read",
    "create_entity_resolution_contract",
    "list_entity_resolution_contracts",
    "patch_entity_resolution_contract",
    "router",
]
