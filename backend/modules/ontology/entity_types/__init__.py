"""Entity type registry services."""

from __future__ import annotations

from backend.modules.ontology.entity_types.crud import entity_type_mark
from backend.modules.ontology.entity_types.service import (
    DuplicateNameError,
    InvalidParentTypeError,
    InvalidPropertyError,
    InvalidStratumError,
    create_type_definition,
    delete_type_definition,
    deprecate_type_definition,
    get_type_definition,
    get_type_definition_by_name,
    list_type_definitions,
    undeprecate_type_definition,
    update_type_definition,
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
    "entity_type_mark",
    "get_type_definition",
    "get_type_definition_by_name",
    "list_type_definitions",
    "undeprecate_type_definition",
    "update_type_definition",
    "validate_properties",
]
