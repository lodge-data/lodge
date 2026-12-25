"""OpenAlex tabular ontology proposal templates."""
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

_OPENALEX_PREFIX = "openalex://"
_OPENALEX_TABLE_TEMPLATES: dict[str, dict[str, Any]] = {
    "works": {
        "entity_type": "publication",
        "display_name": "Publication",
        "identity_columns": ["work_id"],
        "name_column": "title",
        "identity_resolution": {
            "identifier_claims": [
                {
                    "namespace": "openalex_work_id",
                    "column": "work_id",
                    "role": "entity_unique",
                },
                {"namespace": "doi", "column": "doi", "role": "entity_unique"},
            ]
        },
        "property_columns": [
            "openalex_url",
            "doi",
            "abstract",
            "publication_year",
            "publication_date",
            "type",
            "cited_by_count",
            "is_open_access",
            "open_access_status",
            "source_name",
            "primary_topic",
            "topics",
            "authors",
            "institutions",
            "author_count",
            "institution_count",
            "referenced_work_count",
            "updated_date",
        ],
    },
    "authors": {
        "entity_type": "author",
        "display_name": "Author",
        "identity_columns": ["author_id"],
        "name_column": "display_name",
        "identity_resolution": {
            "identifier_claims": [
                {
                    "namespace": "openalex_author_id",
                    "column": "author_id",
                    "role": "entity_unique",
                },
                {"namespace": "orcid", "column": "orcid", "role": "entity_unique"},
            ]
        },
        "property_columns": [
            "orcid",
            "works_count",
            "cited_by_count",
            "works_in_subset",
            "subset_cited_by_count",
        ],
    },
    "institutions": {
        "entity_type": "institution",
        "display_name": "Institution",
        "identity_columns": ["institution_id"],
        "name_column": "display_name",
        "identity_resolution": {
            "identifier_claims": [
                {
                    "namespace": "openalex_institution_id",
                    "column": "institution_id",
                    "role": "entity_unique",
                },
                {"namespace": "ror_id", "column": "ror", "role": "entity_unique"},
            ]
        },
        "property_columns": ["country_code", "type", "ror"],
    },
    "authorships": {
        "entity_type": "authorship",
        "display_name": "Authorship",
        # OpenAlex emits one row per work-author-institution affiliation.
        # Institution must be part of identity or multi-affiliation authorships
        # collapse to one entity and lose deterministic institution edges.
        "identity_columns": ["work_id", "author_id", "institution_id"],
        "identity_resolution": {
            "identifier_claims": [
                {
                    "namespace": "openalex_work_id",
                    "column": "work_id",
                    "role": "composite_component",
                },
                {
                    "namespace": "openalex_author_id",
                    "column": "author_id",
                    "role": "composite_component",
                },
                {
                    "namespace": "openalex_institution_id",
                    "column": "institution_id",
                    "role": "composite_component",
                },
            ],
            "composite_from_identity_columns": True,
        },
        "name_template": "{author_name} / {work_title}",
        "property_columns": [
            "work_title",
            "author_name",
            "author_position",
            "institution_name",
            "publication_year",
            "is_corresponding",
        ],
        "allow_blank_identity_values": True,
        "property_provenance_mode": "row",
        "profile_consolidation_mode": "deferred",
        "relationships": [
            {
                "relationship_type": "authorship_author",
                "source_columns": ["author_id"],
                "target_key": "authors",
                "target_identity_columns": ["author_id"],
                "target_entity_type": "author",
                "unresolved_target_policy": {
                    "mode": "scoped_entity",
                    "key": "openalex_authorship_missing_author_id",
                    "entity_type": "author",
                    "identity_columns": ["work_id", "author_name", "author_position"],
                    "name_column": "author_name",
                    "property_mappings": [
                        {
                            "property": "author_position",
                            "column": "author_position",
                            "type": "string",
                        },
                        {"property": "source_work_id", "column": "work_id", "type": "string"},
                    ],
                },
            },
            {
                "relationship_type": "authorship_publication",
                "source_columns": ["work_id"],
                "target_key": "works",
                "target_identity_columns": ["work_id"],
                "target_entity_type": "publication",
            },
            {
                "relationship_type": "authorship_institution",
                "source_columns": ["institution_id"],
                "target_key": "institutions",
                "target_identity_columns": ["institution_id"],
                "target_entity_type": "institution",
            },
        ],
        "semantic_fact_lifts": [
            {
                "key": "authored_publication",
                "endpoint_roles": {
                    "author": {
                        "relationship_type": "authorship_author",
                        "entity_type": "author",
                    },
                    "publication": {
                        "relationship_type": "authorship_publication",
                        "entity_type": "publication",
                    },
                },
                "relationships": [
                    {
                        "relationship_type": "authored",
                        "from_role": "author",
                        "to_role": "publication",
                        "from_entity_type": "author",
                        "to_entity_type": "publication",
                    }
                ],
                "fact_property_mappings": [
                    {"property": "publication_year", "source_property": "publication_year"},
                    {"property": "author_position", "source_property": "author_position"},
                    {"property": "is_corresponding", "source_property": "is_corresponding"},
                ],
            }
        ],
    },
    "coauthorship_edges": {
        "entity_type": "coauthorship_edge",
        "display_name": "Coauthorship Edge",
        "identity_columns": ["source_author_id", "target_author_id", "work_id"],
        "name_template": "{source_author_name} + {target_author_name} / {work_title}",
        "property_columns": [
            "source_author_name",
            "target_author_name",
            "work_title",
            "publication_year",
            "weight",
        ],
        "property_provenance_mode": "row",
        "profile_consolidation_mode": "deferred",
        "relationships": [
            {
                "relationship_type": "coauthorship_source_author",
                "source_columns": ["source_author_id"],
                "target_key": "authors",
                "target_identity_columns": ["author_id"],
                "target_entity_type": "author",
            },
            {
                "relationship_type": "coauthorship_target_author",
                "source_columns": ["target_author_id"],
                "target_key": "authors",
                "target_identity_columns": ["author_id"],
                "target_entity_type": "author",
            },
            {
                "relationship_type": "coauthorship_publication",
                "source_columns": ["work_id"],
                "target_key": "works",
                "target_identity_columns": ["work_id"],
                "target_entity_type": "publication",
            },
        ],
        "semantic_fact_lifts": [
            {
                "key": "coauthored_with_author_pair",
                "endpoint_roles": {
                    "source_author": {
                        "relationship_type": "coauthorship_source_author",
                        "entity_type": "author",
                    },
                    "target_author": {
                        "relationship_type": "coauthorship_target_author",
                        "entity_type": "author",
                    },
                    "publication": {
                        "relationship_type": "coauthorship_publication",
                        "entity_type": "publication",
                    },
                },
                "relationships": [
                    {
                        "relationship_type": "coauthored_with",
                        "from_role": "source_author",
                        "to_role": "target_author",
                        "from_entity_type": "author",
                        "to_entity_type": "author",
                    }
                ],
                "fact_property_mappings": [
                    {"property": "publication_year", "source_property": "publication_year"},
                    {"property": "work_title", "source_property": "work_title"},
                    {"property": "weight", "source_property": "weight"},
                ],
            }
        ],
    },
}
def _openalex_table_key(datatable: DataTable) -> str | None:
    source = datatable.source_path or datatable.source_filename or ""
    if source.startswith(_OPENALEX_PREFIX) and "/" in source:
        key = source.rsplit("/", 1)[-1].strip().lower()
        if key in _OPENALEX_TABLE_TEMPLATES:
            return key
    display = _slug(datatable.display_name or "")
    for key in _OPENALEX_TABLE_TEMPLATES:
        if display.endswith(f"_{key}") or display == key:
            return key
    return None
def _openalex_source_path_table_key(datatable: DataTable) -> str | None:
    source = datatable.source_path or ""
    if not source.startswith(_OPENALEX_PREFIX) or "/" not in source:
        return None
    key = source.rsplit("/", 1)[-1].strip().lower()
    return key if key in _OPENALEX_TABLE_TEMPLATES else None
def _openalex_sibling_table(
    session: Session,
    *,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    target_key: str,
) -> DataTable | None:
    source = datatable.source_path or ""
    if not source.startswith(_OPENALEX_PREFIX) or "/" not in source:
        return None
    target_source_path = f"{source.rsplit('/', 1)[0]}/{target_key}"
    stmt = (
        select(DataTable)
        .where(col(DataTable.project_id) == datatable.project_id)
        .where(col(DataTable.source_path) == target_source_path)
        .where(col(DataTable.archived_at).is_(None))
        .limit(1)
    )
    stmt = _tenant_filter(stmt, DataTable, tenant_id)
    return session.scalars(stmt).one_or_none()
def _openalex_mapping_config(
    session: Session,
    *,
    datatable: DataTable,
    profile: TabularOntologyProfile,
    tenant_id: uuid.UUID | None,
) -> dict[str, Any] | None:
    table_key = _openalex_table_key(datatable)
    if not table_key:
        return None
    template = _OPENALEX_TABLE_TEMPLATES[table_key]
    source_columns = _ontology_source_column_names(datatable)
    source_set = set(source_columns)
    identity_columns = [column for column in template["identity_columns"] if column in source_set]
    if identity_columns != template["identity_columns"]:
        return None
    name_column = template.get("name_column")
    if name_column not in source_set:
        name_column = None
    name_template = str(template.get("name_template") or "")
    if name_template:
        template_tokens = set(_NAME_TEMPLATE_TOKEN_RE.findall(name_template))
        if not template_tokens.issubset(source_set):
            name_template = ""

    property_columns = [
        column
        for column in template.get("property_columns", [])
        if column in source_set
        and column not in identity_columns
        and column != name_column
        and not _is_lodge_metadata_column(column)
    ]
    property_mappings = [
        {
            "property": _property_slug(column),
            "column": column,
            "type": _profile_property_type(profile, column),
        }
        for column in property_columns
    ]

    relationship_mappings: list[dict[str, Any]] = []
    for relationship in template.get("relationships", []):
        source_rel_columns = [
            column
            for column in relationship.get("source_columns", [])
            if isinstance(column, str) and column in source_set
        ]
        target_identity_columns = [
            column
            for column in relationship.get("target_identity_columns", [])
            if isinstance(column, str)
        ]
        target_key = str(relationship.get("target_key") or "")
        target_table = (
            _openalex_sibling_table(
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
            mapping = {
                "relationship_type": relationship["relationship_type"],
                "source_columns": source_rel_columns,
                "target_datatable_id": str(target_table.id),
                "target_identity_columns": target_identity_columns,
                "target_entity_type": relationship.get("target_entity_type"),
                "confidence": 0.98,
            }
            if isinstance(relationship.get("unresolved_target_policy"), dict):
                mapping["unresolved_target_policy"] = relationship["unresolved_target_policy"]
            relationship_mappings.append(
                mapping
            )

    config: dict[str, Any] = {
        "entity_type": template["entity_type"],
        "display_name": template["display_name"],
        "identity_columns": identity_columns,
        "name_column": name_column,
        "property_mappings": property_mappings,
        "relationship_mappings": relationship_mappings,
        "aggregation": "row_per_entity",
        "profile_consolidation_mode": "deferred",
    }
    if name_template:
        config["name_template"] = name_template
    if template.get("allow_blank_identity_values") is True:
        config["allow_blank_identity_values"] = True
    identity_resolution = _identity_resolution_config_from_template(template, source_set)
    if identity_resolution:
        config["identity_resolution"] = identity_resolution
    configured_relationship_types = {
        str(relationship.get("relationship_type") or "")
        for relationship in relationship_mappings
        if isinstance(relationship, dict)
    }
    semantic_fact_lifts = [
        lift
        for lift in template.get("semantic_fact_lifts") or []
        if _semantic_fact_lift_roles_configured(lift, configured_relationship_types)
    ]
    if semantic_fact_lifts:
        config["semantic_fact_lifts"] = semantic_fact_lifts
    return config
def _semantic_fact_lift_roles_configured(
    lift: dict[str, Any],
    configured_relationship_types: set[str],
) -> bool:
    roles = lift.get("endpoint_roles")
    if not isinstance(roles, dict) or not roles:
        return False
    return all(
        isinstance(role, dict)
        and str(role.get("relationship_type") or "") in configured_relationship_types
        for role in roles.values()
    )
def openalex_source_identity_definition(datatable: DataTable) -> dict[str, Any] | None:
    """Return the source-defined identity block for an OpenAlex table."""
    table_key = _openalex_source_path_table_key(datatable)
    if not table_key:
        return None
    template = _OPENALEX_TABLE_TEMPLATES[table_key]
    source_column_set = set(_ontology_source_column_names(datatable))
    identity_columns = [
        column for column in template["identity_columns"] if column in source_column_set
    ]
    if identity_columns != template["identity_columns"]:
        return None
    identity_resolution = _identity_resolution_config_from_template(template, source_column_set)
    if not identity_resolution:
        return None
    relationship_definitions = []
    for relationship in template.get("relationships") or []:
        if not isinstance(relationship, dict):
            continue
        policy = relationship.get("unresolved_target_policy")
        if not isinstance(policy, dict):
            continue
        policy_columns = _unresolved_target_policy_columns(policy)
        if not policy_columns.issubset(source_column_set):
            continue
        relationship_definitions.append(
            {
                "relationship_type": relationship.get("relationship_type"),
                "target_identity_columns": relationship.get("target_identity_columns"),
                "target_entity_type": relationship.get("target_entity_type"),
                "unresolved_target_policy": policy,
            }
        )
    definition = {
        "source_kind": "openalex",
        "table_key": table_key,
        "entity_type": template["entity_type"],
        "identity_columns": identity_columns,
        "identity_resolution": identity_resolution,
    }
    default_keys = ("property_provenance_mode", "profile_consolidation_mode")
    materialization_defaults = {key: template[key] for key in default_keys if key in template}
    if materialization_defaults:
        definition["materialization_defaults"] = materialization_defaults
    if relationship_definitions:
        definition["relationship_definitions"] = relationship_definitions
    return definition


def _unresolved_target_policy_columns(policy: dict[str, Any]) -> set[str]:
    columns = {item for item in policy.get("identity_columns") or [] if isinstance(item, str)}
    name_column = policy.get("name_column")
    if isinstance(name_column, str):
        columns.add(name_column)
    for item in policy.get("property_mappings") or []:
        if isinstance(item, dict) and isinstance(item.get("column"), str):
            columns.add(str(item["column"]))
    return columns
