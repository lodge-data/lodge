"""Service layer for project-scoped relationship type definitions.

CRUD lives in ``crud.py``, from/to/cardinality/name validation in
``validation.py``, inference-policy normalization in
``inference_policy.py``. This module re-exports all three so existing import
sites (``backend.modules.ontology.relationship_types.service``) keep working
unchanged.
"""

from __future__ import annotations

from backend.modules.ontology.relationship_types.crud import (
    create_relationship_type,
    delete_relationship_type,
    deprecate_relationship_type,
    get_relationship_type,
    list_relationship_types,
    undeprecate_relationship_type,
    update_relationship_type,
)
from backend.modules.ontology.relationship_types.inference_policy import (
    InvalidInferencePolicyError,
    normalize_relationship_inference_policy,
)
from backend.modules.ontology.relationship_types.validation import (
    UnknownCardinalityError,
    UnknownEntityTypeError,
)

__all__ = [
    "InvalidInferencePolicyError",
    "UnknownCardinalityError",
    "UnknownEntityTypeError",
    "create_relationship_type",
    "delete_relationship_type",
    "deprecate_relationship_type",
    "get_relationship_type",
    "list_relationship_types",
    "normalize_relationship_inference_policy",
    "undeprecate_relationship_type",
    "update_relationship_type",
]
