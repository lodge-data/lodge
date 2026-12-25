"""Relationship type registry services."""

from __future__ import annotations

from backend.modules.ontology.relationship_types.service import (
    InvalidInferencePolicyError,
    UnknownCardinalityError,
    UnknownEntityTypeError,
    create_relationship_type,
    delete_relationship_type,
    deprecate_relationship_type,
    get_relationship_type,
    list_relationship_types,
    normalize_relationship_inference_policy,
    undeprecate_relationship_type,
    update_relationship_type,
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
