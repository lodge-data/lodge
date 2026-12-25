"""Repair legacy tabular mappings from durable source identity definitions."""

from __future__ import annotations

import uuid
from typing import Any, Callable

from sqlmodel import Session, col, select

from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.identity_resolution.source_contracts.source_contracts import (
    compile_tabular_source_identity_contract,
)
from backend.modules.ontology.identity_resolution.types import (
    InvalidResolutionContractError,
    _normalize_key,
)
from backend.modules.ontology.tabular_mapping.sources.clinicaltrials import (
    clinicaltrials_gov_source_identity_definition,
)
from backend.modules.ontology.tabular_mapping.sources.openalex import (
    openalex_source_identity_definition,
)

SourceIdentityDefinition = dict[str, Any]
SourceIdentityDefinitionBuilder = Callable[[DataTable], SourceIdentityDefinition | None]

SOURCE_IDENTITY_DEFINITION_BUILDERS: tuple[SourceIdentityDefinitionBuilder, ...] = (
    clinicaltrials_gov_source_identity_definition,
    openalex_source_identity_definition,
)
MAX_SOURCE_IDENTITY_REPAIR_DETAILS = 100


def repair_source_identity_definitions_for_project(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_names: list[str] | None = None,
) -> dict[str, Any]:
    """Patch active mappings that predate source-defined identity metadata."""

    selected = {_normalize_key(item) for item in entity_type_names or [] if item.strip()}
    result: dict[str, Any] = {
        "mappings_scanned": 0,
        "mappings_repaired": 0,
        "mappings_already_source_defined": 0,
        "mappings_without_source_definition": 0,
        "mappings_incompatible": 0,
        "mappings_invalid": 0,
        "detail_limit": MAX_SOURCE_IDENTITY_REPAIR_DETAILS,
        "repair_details_truncated": 0,
        "skip_details_truncated": 0,
        "repairs": [],
        "skips": [],
    }
    for mapping, datatable in _active_mappings(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_names=selected,
    ):
        config = dict(mapping.mapping_config or {})
        entity_type = _normalize_key(str(config.get("entity_type") or ""))
        if selected and entity_type not in selected:
            continue
        result["mappings_scanned"] += 1
        identity_definition = _source_identity_definition(datatable)
        if identity_definition is None:
            generic_status = _generic_source_contract_status(mapping=mapping, config=config)
            if generic_status["status"] == "already_source_defined":
                result["mappings_already_source_defined"] += 1
                continue
            if generic_status["status"] == "invalid":
                result["mappings_invalid"] += 1
                _skip(result, mapping=mapping, reason=generic_status["reason"])
                continue
            _skip(result, mapping=mapping, reason="no_source_identity_definition")
            result["mappings_without_source_definition"] += 1
            continue
        repaired = _repair_mapping_config(
            mapping=mapping,
            config=config,
            identity_definition=identity_definition,
        )
        if repaired["status"] == "repaired":
            mapping.mapping_config = repaired["mapping_config"]
            session.add(mapping)
            result["mappings_repaired"] += 1
            _append_detail(
                result,
                key="repairs",
                truncated_key="repair_details_truncated",
                detail=repaired["summary"],
            )
        elif repaired["status"] == "already_source_defined":
            result["mappings_already_source_defined"] += 1
        elif repaired["status"] == "invalid":
            result["mappings_invalid"] += 1
            _skip(result, mapping=mapping, reason=repaired["reason"])
        else:
            result["mappings_incompatible"] += 1
            _skip(result, mapping=mapping, reason=repaired["reason"])
    session.flush()
    return result


def _repair_mapping_config(
    *,
    mapping: TabularOntologyMapping,
    config: dict[str, Any],
    identity_definition: SourceIdentityDefinition,
) -> dict[str, Any]:
    entity_type = _normalize_key(str(config.get("entity_type") or ""))
    expected_entity_type = _normalize_key(str(identity_definition.get("entity_type") or ""))
    if entity_type != expected_entity_type:
        return {
            "status": "incompatible",
            "reason": f"entity_type {entity_type!r} does not match source {expected_entity_type!r}",
        }
    identity_columns = [str(item) for item in config.get("identity_columns") or []]
    expected_identity_columns = [
        str(item) for item in identity_definition.get("identity_columns") or []
    ]
    identity_resolution = _identity_resolution_for_mapping_columns(
        identity_definition=identity_definition,
        identity_columns=identity_columns,
        expected_identity_columns=expected_identity_columns,
    )
    identity_columns_repaired = False
    if identity_resolution is None and identity_definition.get("repair_identity_columns") is True:
        identity_columns = expected_identity_columns
        identity_resolution = dict(identity_definition["identity_resolution"])
        identity_columns_repaired = True
    if identity_resolution is None:
        return {
            "status": "incompatible",
            "reason": "identity_columns do not match source identity definition",
        }
    relationship_mappings = _repair_relationship_mappings(
        config.get("relationship_mappings"),
        identity_definition=identity_definition,
    )
    materialization_defaults = _materialization_defaults(identity_definition)
    if (
        config.get("identity_resolution") == identity_resolution
        and relationship_mappings == config.get("relationship_mappings")
        and all(config.get(key) == value for key, value in materialization_defaults.items())
    ):
        return {"status": "already_source_defined"}
    repaired = {
        **config,
        "identity_columns": identity_columns,
        "identity_resolution": identity_resolution,
        **materialization_defaults,
    }
    if relationship_mappings is not None:
        repaired["relationship_mappings"] = relationship_mappings
    try:
        compile_tabular_source_identity_contract(
            mapping_config=repaired,
            mapping_id=mapping.id,
            datatable_id=mapping.datatable_id,
            schema_fingerprint=mapping.schema_fingerprint,
        )
    except InvalidResolutionContractError as exc:
        return {"status": "invalid", "reason": str(exc)}
    return {
        "status": "repaired",
        "mapping_config": repaired,
        "summary": {
            "mapping_id": str(mapping.id),
            "datatable_id": str(mapping.datatable_id),
            "entity_type": entity_type,
            "source_kind": identity_definition.get("source_kind"),
            "table_key": identity_definition.get("table_key"),
            "identifier_namespaces": [
                claim["namespace"]
                for claim in identity_resolution.get("identifier_claims") or []
                if isinstance(claim, dict) and claim.get("namespace")
            ],
            "relationship_policies": _relationship_policy_summary(
                before=config.get("relationship_mappings"),
                after=relationship_mappings,
            ),
            "materialization_defaults": sorted(materialization_defaults),
            "identity_columns_repaired": identity_columns_repaired,
        },
    }


def _materialization_defaults(identity_definition: SourceIdentityDefinition) -> dict[str, Any]:
    raw_defaults = identity_definition.get("materialization_defaults")
    if not isinstance(raw_defaults, dict):
        return {}
    allowed = {
        "property_provenance_mode",
        "profile_consolidation_mode",
    }
    return {key: value for key, value in raw_defaults.items() if key in allowed}


def _repair_relationship_mappings(
    relationship_mappings: Any,
    *,
    identity_definition: SourceIdentityDefinition,
) -> list[dict[str, Any]] | None:
    if not isinstance(relationship_mappings, list):
        return None
    definitions = [
        item
        for item in identity_definition.get("relationship_definitions") or []
        if isinstance(item, dict)
    ]
    if not definitions:
        return list(relationship_mappings)
    repaired: list[dict[str, Any]] = []
    for relationship in relationship_mappings:
        if not isinstance(relationship, dict):
            repaired.append(relationship)
            continue
        match = _matching_relationship_definition(relationship, definitions=definitions)
        if match is None or not isinstance(match.get("unresolved_target_policy"), dict):
            repaired.append(dict(relationship))
            continue
        repaired.append(
            {
                **relationship,
                "unresolved_target_policy": match["unresolved_target_policy"],
            }
        )
    return repaired


def _matching_relationship_definition(
    relationship: dict[str, Any],
    *,
    definitions: list[dict[str, Any]],
) -> dict[str, Any] | None:
    rel_type = str(relationship.get("relationship_type") or "")
    target_type = str(relationship.get("target_entity_type") or "")
    target_identity_columns = [
        str(item) for item in relationship.get("target_identity_columns") or []
    ]
    for definition in definitions:
        if str(definition.get("relationship_type") or "") != rel_type:
            continue
        if str(definition.get("target_entity_type") or "") != target_type:
            continue
        expected_identity_columns = [
            str(item) for item in definition.get("target_identity_columns") or []
        ]
        if expected_identity_columns != target_identity_columns:
            continue
        return definition
    return None


def _relationship_policy_summary(
    *,
    before: Any,
    after: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    if not isinstance(before, list) or after is None:
        return []
    summary: list[dict[str, Any]] = []
    for original, repaired in zip(before, after):
        if not isinstance(original, dict) or not isinstance(repaired, dict):
            continue
        if original.get("unresolved_target_policy") == repaired.get(
            "unresolved_target_policy"
        ):
            continue
        summary.append(
            {
                "relationship_type": repaired.get("relationship_type"),
                "policy": "unresolved_target_policy",
            }
        )
    return summary


def _identity_resolution_for_mapping_columns(
    *,
    identity_definition: SourceIdentityDefinition,
    identity_columns: list[str],
    expected_identity_columns: list[str],
) -> dict[str, Any] | None:
    if identity_columns == expected_identity_columns:
        return dict(identity_definition["identity_resolution"])
    expected = set(expected_identity_columns)
    if any(column not in expected and not column.startswith("__") for column in identity_columns):
        return None
    source_resolution = dict(identity_definition["identity_resolution"])
    source_claims = [
        claim
        for claim in source_resolution.get("identifier_claims") or []
        if isinstance(claim, dict) and claim.get("column") in identity_columns
    ]
    if not source_claims:
        return None
    repaired = {**source_resolution, "identifier_claims": source_claims}
    repaired["composite_from_identity_columns"] = True
    return repaired


def _source_identity_definition(datatable: DataTable) -> SourceIdentityDefinition | None:
    for builder in SOURCE_IDENTITY_DEFINITION_BUILDERS:
        definition = builder(datatable)
        if definition is not None:
            return definition
    return None


def _generic_source_contract_status(
    *,
    mapping: TabularOntologyMapping,
    config: dict[str, Any],
) -> dict[str, str]:
    try:
        compiled = compile_tabular_source_identity_contract(
            mapping_config=config,
            mapping_id=mapping.id,
            datatable_id=mapping.datatable_id,
            schema_fingerprint=mapping.schema_fingerprint,
        )
    except InvalidResolutionContractError as exc:
        return {"status": "invalid", "reason": str(exc)}
    if compiled is None:
        return {"status": "missing"}
    return {"status": "already_source_defined"}


def _active_mappings(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_names: set[str],
) -> list[tuple[TabularOntologyMapping, DataTable]]:
    stmt = (
        select(TabularOntologyMapping, DataTable)
        .join(DataTable, col(TabularOntologyMapping.datatable_id) == col(DataTable.id))
        .where(col(TabularOntologyMapping.project_id) == project_id)
        .where(col(TabularOntologyMapping.status) == "active")
        .where(col(DataTable.archived_at).is_(None))
        .order_by(col(TabularOntologyMapping.approved_at).asc(), col(TabularOntologyMapping.id))
    )
    if tenant_id is None:
        stmt = stmt.where(col(TabularOntologyMapping.tenant_id).is_(None))
        stmt = stmt.where(col(DataTable.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(TabularOntologyMapping.tenant_id) == tenant_id)
        stmt = stmt.where(col(DataTable.tenant_id) == tenant_id)
    if entity_type_names:
        stmt = stmt.where(
            TabularOntologyMapping.mapping_config["entity_type"].astext.in_(
                sorted(entity_type_names)
            )
        )
    return list(session.exec(stmt).all())


def _skip(result: dict[str, Any], *, mapping: TabularOntologyMapping, reason: str) -> None:
    _append_detail(
        result,
        key="skips",
        truncated_key="skip_details_truncated",
        detail={
            "mapping_id": str(mapping.id),
            "datatable_id": str(mapping.datatable_id),
            "reason": reason,
        },
    )


def _append_detail(
    result: dict[str, Any],
    *,
    key: str,
    truncated_key: str,
    detail: dict[str, Any],
) -> None:
    if len(result[key]) >= MAX_SOURCE_IDENTITY_REPAIR_DETAILS:
        result[truncated_key] += 1
        return
    result[key].append(detail)
