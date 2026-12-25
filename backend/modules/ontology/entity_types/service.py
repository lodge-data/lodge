"""Service layer for project-scoped entity type definitions.

CRUD lives in ``crud.py``, property shape validation in
``validation.py`` and operational-config validation in
``operational_config_validation.py``. This module re-exports both so existing import sites
(``backend.modules.ontology.entity_types.service``) keep working unchanged.
"""

from __future__ import annotations

from backend.modules.ontology.entity_types.crud import (
    create_type_definition,
    delete_type_definition,
    deprecate_type_definition,
    get_type_definition,
    get_type_definition_by_name,
    list_type_definitions,
    undeprecate_type_definition,
    update_type_definition,
)
from backend.modules.ontology.entity_types.operational_config_validation import (
    validate_operational_config,
)
from backend.modules.ontology.entity_types.validation import (
    DuplicateNameError,
    InvalidParentTypeError,
    InvalidPropertyError,
    InvalidStratumError,
    validate_properties,
)

__all__ = [
    "DuplicateNameError",
    "InvalidParentTypeError",
    "InvalidPropertyError",
    "InvalidStratumError",
    "create_type_definition",
    "delete_type_definition",
    "deprecate_type_definition",
    "get_type_definition",
    "get_type_definition_by_name",
    "list_type_definitions",
    "undeprecate_type_definition",
    "update_type_definition",
    "validate_operational_config",
    "validate_properties",
]
