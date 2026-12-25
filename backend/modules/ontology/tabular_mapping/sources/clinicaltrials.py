"""ClinicalTrials.gov tabular ontology proposal templates."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyProfile
from backend.modules.ontology.tabular_mapping.common import (
    _NAME_TEMPLATE_TOKEN_RE,
    _identity_resolution_config_from_template,
    _is_lodge_metadata_column,
    _ontology_source_column_names,
    _property_slug,
    _slug,
    _tenant_filter,
)
from backend.modules.ontology.tabular_mapping.profile import _profile_property_type

_CLINICALTRIALS_GOV_PREFIX = "clinicaltrials_gov:"
_CLINICALTRIALS_GOV_TEMPLATES: dict[str, dict[str, Any]] = {
    "studies": {
        "entity_type": "clinical_trial",
        "display_name": "Clinical Trial",
        "identity_columns": ["nct_id"],
        "name_column": "brief_title",
        "identity_resolution": {
            "identifier_claims": [
                {"namespace": "nct_id", "column": "nct_id", "role": "entity_unique"}
            ]
        },
    },
    "sponsors": {
        "entity_type": "clinical_trial_sponsor",
        "display_name": "Clinical Trial Sponsor",
        "identity_columns": ["nct_id", "sponsor_role", "sponsor_name"],
        "name_column": "sponsor_name",
        "identity_resolution": {
            "identifier_claims": [
                {"namespace": "nct_id", "column": "nct_id", "role": "composite_component"}
            ],
            "composite_from_identity_columns": True,
        },
        "property_columns": ["study_title", "sponsor_class", "synced_at"],
        "relationship": {
            "relationship_type": "sponsors_clinical_trial",
            "source_columns": ["nct_id"],
            "target_key": "studies",
            "target_identity_columns": ["nct_id"],
            "target_entity_type": "clinical_trial",
        },
    },
    "conditions": {
        "entity_type": "clinical_condition",
        "display_name": "Clinical Condition",
        "identity_columns": ["condition"],
        "name_column": "condition",
        "property_columns": [],
        "relationship": {
            "relationship_type": "studied_in_clinical_trial",
            "source_columns": ["nct_id"],
            "target_key": "studies",
            "target_identity_columns": ["nct_id"],
            "target_entity_type": "clinical_trial",
        },
    },
    "interventions": {
        "entity_type": "clinical_intervention",
        "display_name": "Clinical Intervention",
        "identity_columns": ["nct_id", "intervention_index"],
        "name_column": "intervention_name",
        "identity_resolution": {
            "identifier_claims": [
                {"namespace": "nct_id", "column": "nct_id", "role": "composite_component"}
            ],
            "composite_from_identity_columns": True,
        },
        "property_columns": [
            "intervention_name",
            "intervention_type",
            "description",
            "arm_group_labels",
            "other_names",
            "synced_at",
        ],
        "relationship": {
            "relationship_type": "tested_in_clinical_trial",
            "source_columns": ["nct_id"],
            "target_key": "studies",
            "target_identity_columns": ["nct_id"],
            "target_entity_type": "clinical_trial",
        },
    },
    "outcomes": {
        "entity_type": "clinical_trial_outcome",
        "display_name": "Clinical Trial Outcome",
        "identity_columns": ["nct_id", "outcome_type", "outcome_index"],
        "name_column": "measure",
        "identity_resolution": {
            "identifier_claims": [
                {"namespace": "nct_id", "column": "nct_id", "role": "composite_component"}
            ],
            "composite_from_identity_columns": True,
        },
        "property_columns": ["study_title", "time_frame", "description", "synced_at"],
        "relationship": {
            "relationship_type": "measured_in_clinical_trial",
            "source_columns": ["nct_id"],
            "target_key": "studies",
            "target_identity_columns": ["nct_id"],
            "target_entity_type": "clinical_trial",
        },
    },
    "locations": {
        "entity_type": "clinical_trial_site",
        "display_name": "Clinical Trial Site",
        "identity_columns": ["nct_id", "location_index"],
        "name_column": "facility",
        "name_template": "{facility} ({city}, {country})",
        "identity_resolution": {
            "identifier_claims": [
                {"namespace": "nct_id", "column": "nct_id", "role": "composite_component"}
            ],
            "composite_from_identity_columns": True,
        },
        "property_columns": [
            "study_title",
            "facility",
            "status",
            "city",
            "state",
            "zip",
            "country",
            "latitude",
            "longitude",
            "contacts_json",
            "synced_at",
        ],
        "relationship": {
            "relationship_type": "hosts_clinical_trial",
            "source_columns": ["nct_id"],
            "target_key": "studies",
            "target_identity_columns": ["nct_id"],
            "target_entity_type": "clinical_trial",
        },
    },
}


def _clinicaltrials_gov_table_key(datatable: DataTable) -> str | None:
    source = datatable.source_path or datatable.source_filename or ""
    if source.startswith(_CLINICALTRIALS_GOV_PREFIX) and ":" in source:
        key = source.rsplit(":", 1)[-1].strip().lower()
        if key in _CLINICALTRIALS_GOV_TEMPLATES:
            return key
    display = _slug(datatable.display_name or "")
    for key in _CLINICALTRIALS_GOV_TEMPLATES:
        if display.endswith(f"_{key}") or display == key:
            return key
    return None


def clinicaltrials_gov_source_identity_definition(datatable: DataTable) -> dict[str, Any] | None:
    """Return durable source identity semantics for ClinicalTrials.gov tables."""

    table_key = _clinicaltrials_gov_table_key(datatable)
    if not table_key:
        return None
    template = _CLINICALTRIALS_GOV_TEMPLATES[table_key]
    source_column_set = set(_ontology_source_column_names(datatable))
    identity_columns = [
        column for column in template["identity_columns"] if column in source_column_set
    ]
    if identity_columns != template["identity_columns"]:
        return None
    identity_resolution = _identity_resolution_config_from_template(template, source_column_set)
    if not identity_resolution:
        return None
    return {
        "source_kind": "clinicaltrials_gov",
        "table_key": table_key,
        "entity_type": template["entity_type"],
        "identity_columns": identity_columns,
        "identity_resolution": identity_resolution,
        "repair_identity_columns": True,
    }


def _clinicaltrials_gov_sibling_table(
    session: Session,
    *,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    target_key: str,
) -> DataTable | None:
    source = datatable.source_path or ""
    if not source.startswith(_CLINICALTRIALS_GOV_PREFIX) or ":" not in source:
        return None
    target_source_path = f"{source.rsplit(':', 1)[0]}:{target_key}"
    stmt = (
        select(DataTable)
        .where(col(DataTable.project_id) == datatable.project_id)
        .where(col(DataTable.source_path) == target_source_path)
        .where(col(DataTable.archived_at).is_(None))
        .limit(1)
    )
    stmt = _tenant_filter(stmt, DataTable, tenant_id)
    return session.scalars(stmt).one_or_none()


def _clinicaltrials_gov_mapping_config(
    session: Session,
    *,
    datatable: DataTable,
    profile: TabularOntologyProfile,
    tenant_id: uuid.UUID | None,
) -> dict[str, Any] | None:
    table_key = _clinicaltrials_gov_table_key(datatable)
    if not table_key:
        return None
    template = _CLINICALTRIALS_GOV_TEMPLATES[table_key]
    source_columns = _ontology_source_column_names(datatable)
    source_column_set = set(source_columns)
    identity_columns = [
        column for column in template["identity_columns"] if column in source_column_set
    ]
    if identity_columns != template["identity_columns"]:
        return None
    name_column = template.get("name_column")
    if name_column not in source_column_set:
        name_column = None
    name_template = str(template.get("name_template") or "")
    if name_template:
        template_tokens = set(_NAME_TEMPLATE_TOKEN_RE.findall(name_template))
        if not template_tokens.issubset(source_column_set):
            name_template = ""

    requested_property_columns = template.get("property_columns")
    if requested_property_columns is None:
        property_columns = [
            column
            for column in source_columns
            if column not in identity_columns and column != name_column
        ]
    else:
        property_columns = [
            column for column in requested_property_columns if column in source_column_set
        ]
    property_mappings = [
        {
            "property": _property_slug(column),
            "column": column,
            "type": _profile_property_type(profile, column),
        }
        for column in property_columns
        if column not in identity_columns and not _is_lodge_metadata_column(column)
    ]

    relationship_mappings: list[dict[str, Any]] = []
    relationship = template.get("relationship")
    if isinstance(relationship, dict):
        source_rel_columns = [
            column
            for column in relationship.get("source_columns", [])
            if isinstance(column, str) and column in source_column_set
        ]
        target_identity_columns = [
            column
            for column in relationship.get("target_identity_columns", [])
            if isinstance(column, str)
        ]
        target_key = str(relationship.get("target_key") or "")
        target_table = (
            _clinicaltrials_gov_sibling_table(
                session,
                datatable=datatable,
                tenant_id=tenant_id,
                target_key=target_key,
            )
            if target_key
            else None
        )
        if (
            target_table is not None
            and source_rel_columns
            and len(source_rel_columns) == len(target_identity_columns)
        ):
            relationship_mappings.append(
                {
                    "relationship_type": relationship["relationship_type"],
                    "source_columns": source_rel_columns,
                    "target_datatable_id": str(target_table.id),
                    "target_identity_columns": target_identity_columns,
                    "target_entity_type": relationship.get("target_entity_type"),
                    "confidence": 0.98,
                }
            )

    config: dict[str, Any] = {
        "entity_type": template["entity_type"],
        "display_name": template["display_name"],
        "identity_columns": identity_columns,
        "name_column": name_column,
        "property_mappings": property_mappings,
        "relationship_mappings": relationship_mappings,
    }
    if name_template:
        config["name_template"] = name_template
    identity_resolution = _identity_resolution_config_from_template(template, source_column_set)
    if identity_resolution:
        config["identity_resolution"] = identity_resolution
    return config
