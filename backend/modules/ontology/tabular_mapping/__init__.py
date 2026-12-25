"""Tabular ontology mapping package."""

from __future__ import annotations

from importlib import import_module
from typing import Any

__all__ = [
    "MappingValidation",
    "MappingValidationError",
    "TABULAR_ONTOLOGY_MATERIALIZATION_KIND",
    "TabularOntologyError",
    "_candidate_keys",
    "_candidate_relationships",
    "_choose_name_column",
    "_ensure_same_tabular_scope",
    "_existing_entity_type_names",
    "_identity_values",
    "_is_lodge_metadata_column",
    "_project_tables",
    "_row_key",
    "_slug",
    "approve_tabular_ontology_proposal",
    "create_manual_tabular_mapping",
    "ensure_fresh_profile",
    "generate_tabular_ontology_proposal",
    "latest_tabular_profile",
    "materialize_entity_profiles_for_ids",
    "materialize_tabular_ontology_mapping",
    "normalize_aggregation",
    "profile_datatable_for_ontology",
    "open_row_stream",
    "read_rows",
    "schema_fingerprint",
    "utcnow",
    "validate_tabular_ontology_mapping",
]


def _service_module() -> Any:
    return import_module("backend.modules.ontology.tabular_mapping.service")


def _profile_module() -> Any:
    return import_module("backend.modules.ontology.tabular_mapping.profile")


def __getattr__(name: str) -> Any:
    if name not in __all__:
        raise AttributeError(name)
    if name in {
        "_candidate_relationships",
        "_project_tables",
    }:
        value = getattr(_profile_module(), name)
        globals()[name] = value
        return value
    value = getattr(_service_module(), name)
    globals()[name] = value
    return value


def materialize_tabular_ontology_mapping(*args: Any, **kwargs: Any) -> Any:
    service = _service_module()
    originals: dict[str, Any] = {}
    for name in (
        "materialize_entity_profiles_for_ids",
        "open_row_stream",
        "read_rows",
        "utcnow",
    ):
        if name in globals():
            originals[name] = getattr(service, name)
            setattr(service, name, globals()[name])
    try:
        return service.materialize_tabular_ontology_mapping(*args, **kwargs)
    finally:
        for name, original in originals.items():
            setattr(service, name, original)
