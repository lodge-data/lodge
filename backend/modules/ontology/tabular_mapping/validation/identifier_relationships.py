"""Validation for relationship entries that resolve targets by identifier claim.

See ``tabular_mapping.identifier_relationships`` for what such an entry means.
An entry is accepted only when its namespace is registered, the target entity
type exists in the project that owns the targets, the relationship type's
target side is that type, and the namespace is declared unique for that type
there: by the type's active resolution contract, or by an active mapping of
the type that writes it as an ``entity_unique`` identifier claim. A namespace
nobody declared unique could name several records, and the entry would
silently link to whichever one a claim happened to land on.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from sqlmodel import Session

from backend.core.ontology.cross_project import relationship_type_definition
from backend.core.ontology.owner_scope import owner_main_scope
from backend.models.knowledge.relationship_type_definitions import ENTITY_TYPE_WILDCARD
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.identity_resolution.types import (
    InvalidIdentityNamespaceError,
    InvalidResolutionContractError,
    normalize_namespace_name,
)
from backend.modules.ontology.tabular_mapping.common import MappingValidationError
from backend.modules.ontology.tabular_mapping.foreign_targets import TARGET_PROJECT_KEY
from backend.modules.ontology.tabular_mapping.identifier_relationships import (
    MAPPING_TARGET_KEYS,
    ROW_REQUIRES_TARGET_KEY,
    SOURCE_RECORD_PROJECT_KEY,
    TARGET_IDENTIFIER_NAMESPACE_KEY,
)
from backend.modules.ontology.tabular_mapping.identifiers.claim_writers import (
    mapping_claim_namespaces,
    unique_namespaces,
)
from backend.modules.ontology.tabular_mapping.identifiers.namespaces import (
    registered_namespace_labels,
    registered_namespace_names,
)
from backend.modules.ontology.tabular_mapping.source_value_format import (
    normalize_source_value_format,
)
from backend.modules.ontology.tabular_mapping.validation.fields import _validate_columns
from backend.modules.ontology.tabular_mapping.validation.record_references import (
    validated_source_records,
)
from backend.modules.ontology.tabular_mapping.validation.type_registry import entity_type_exists


def validate_identifier_relationship(
    session: Session,
    *,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    mapping_config: Mapping[str, Any],
    rel: dict[str, Any],
    idx: int,
    rel_type: str,
    foreign: uuid.UUID | None,
) -> dict[str, Any]:
    """The validated entry, with its namespace normalized; raises on any defect."""

    label = f"relationship_mappings[{idx}]"
    present = [key for key in MAPPING_TARGET_KEYS if rel.get(key) not in (None, "", [])]
    if present:
        raise MappingValidationError(
            f"{label} resolves targets by {TARGET_IDENTIFIER_NAMESPACE_KEY}, so it cannot "
            f"also set {present}: a target is either one mapping's rows or an identifier."
        )
    if rel.get("unresolved_target_policy") not in (None, "skip"):
        raise MappingValidationError(
            f"{label}: a target found by identifier is never created; remove "
            "unresolved_target_policy. Values no record holds stay unresolved."
        )
    if rel.get(ROW_REQUIRES_TARGET_KEY) not in (None, True, False):
        raise MappingValidationError(f"{label}.{ROW_REQUIRES_TARGET_KEY} must be true or false.")
    source_columns = rel.get("source_columns")
    if (
        not isinstance(source_columns, list)
        or len(source_columns) != 1
        or not isinstance(source_columns[0], str)
        or not source_columns[0]
    ):
        raise MappingValidationError(
            f"{label}.source_columns must name exactly one column, the one holding the "
            f"{TARGET_IDENTIFIER_NAMESPACE_KEY} value or the ids of records that claim it."
        )
    _validate_columns(datatable, source_columns, f"{label}.source_columns")
    source_value_format = normalize_source_value_format(
        rel.get("source_value_format"), label=f"{label}.source_value_format"
    )
    raw_namespace = str(rel.get(TARGET_IDENTIFIER_NAMESPACE_KEY))
    try:
        namespace = normalize_namespace_name(raw_namespace)
    except InvalidIdentityNamespaceError as exc:
        raise MappingValidationError(f"{label}.{TARGET_IDENTIFIER_NAMESPACE_KEY}: {exc}") from exc
    if namespace != raw_namespace:
        # The saved entry is what every reader of the mapping sees; it must name
        # the namespace exactly as claims store it.
        raise MappingValidationError(
            f"{label}.{TARGET_IDENTIFIER_NAMESPACE_KEY}: write {namespace!r}, the registered "
            f"name, instead of {raw_namespace!r}."
        )
    if namespace not in registered_namespace_names(session, tenant_id=tenant_id):
        raise MappingValidationError(
            f"{label}.{TARGET_IDENTIFIER_NAMESPACE_KEY} {namespace!r} is not a registered "
            "identity namespace."
        )
    entity_type = str(rel.get("target_entity_type") or "").strip()
    if not entity_type:
        raise MappingValidationError(
            f"{label} resolves targets by identifier, so it must name target_entity_type."
        )
    target_project_id = foreign or datatable.project_id
    _require_declared_target_type(
        session,
        project_id=datatable.project_id,
        rel_type=rel_type,
        entity_type=entity_type,
        label=label,
    )
    with owner_main_scope(target_project_id, session):
        if not entity_type_exists(
            session, project_id=target_project_id, tenant_id=tenant_id, name=entity_type
        ):
            raise MappingValidationError(
                f"{label}: entity type {entity_type!r} does not exist in project "
                f"{target_project_id}."
            )
        if namespace not in unique_namespaces(
            session, project_id=target_project_id, tenant_id=tenant_id, entity_type=entity_type
        ):
            raise MappingValidationError(
                f"{label}: {namespace!r} is not declared unique for {entity_type!r} in project "
                f"{target_project_id}. Declare it entity_unique in that type's resolution "
                "contract, or in the identity_resolution.identifier_claims of the mapping "
                "that writes it, so one value names one record."
            )
    if (
        foreign is None
        and entity_type == str(mapping_config.get("entity_type") or "")
        and namespace in _own_unique_namespaces(mapping_config)
    ):
        raise MappingValidationError(
            f"{label} targets the records this mapping creates. Link them with "
            "target_mapping_id naming this mapping, which resolves rows this run has "
            "not written yet."
        )
    source_records = validated_source_records(
        session, project_id=datatable.project_id, tenant_id=tenant_id, rel=rel, label=label
    )
    validated = dict(
        rel,
        relationship_type=rel_type,
        source_value_format=source_value_format,
        target_entity_type=entity_type,
        **{TARGET_IDENTIFIER_NAMESPACE_KEY: namespace},
        **source_records,
    )
    if foreign is None:
        validated.pop(TARGET_PROJECT_KEY, None)
    if SOURCE_RECORD_PROJECT_KEY not in source_records:
        validated.pop(SOURCE_RECORD_PROJECT_KEY, None)
    return validated


def _require_declared_target_type(
    session: Session, *, project_id: uuid.UUID, rel_type: str, entity_type: str, label: str
) -> None:
    definition = relationship_type_definition(session, project_id, rel_type)
    if definition is None or definition.deprecated_at is not None:
        return
    declared = definition.to_entity_type
    if declared and declared not in (ENTITY_TYPE_WILDCARD, entity_type):
        raise MappingValidationError(
            f"{label}: relationship type {rel_type!r} links to {declared!r}, not "
            f"target_entity_type {entity_type!r}."
        )


def _own_unique_namespaces(mapping_config: Mapping[str, Any]) -> set[str]:
    try:
        return mapping_claim_namespaces(mapping_config, unique_only=True)
    except (InvalidIdentityNamespaceError, InvalidResolutionContractError) as exc:
        raise MappingValidationError(str(exc)) from exc


def identifier_target_namespace_options(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str,
) -> list[tuple[str, str]]:
    """(name, display name) of every namespace an entry targeting this type may name.

    The same rule save validation applies, read on the project's Main: the
    type exists there and the namespace is registered and declared unique for it.
    """

    with owner_main_scope(project_id, session):
        if not entity_type_exists(
            session, project_id=project_id, tenant_id=tenant_id, name=entity_type
        ):
            return []
        declared = unique_namespaces(
            session, project_id=project_id, tenant_id=tenant_id, entity_type=entity_type
        )
    labels = registered_namespace_labels(session, tenant_id=tenant_id, names=declared)
    return sorted(labels.items(), key=lambda item: item[1].lower())


__all__ = [
    "identifier_target_namespace_options",
    "validate_identifier_relationship",
]
