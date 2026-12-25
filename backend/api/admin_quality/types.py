"""Admin quality rule type catalog."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from backend.api.admin_quality.schemas import (
    QualityRuleTypeDefinition,
    QualityRuleTypeDefinitionsResponse,
)
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.core.auth.base import AuthUser
from backend.modules.quality import RULE_TYPES

router = APIRouter()

RULE_TYPE_DEFINITIONS: dict[str, QualityRuleTypeDefinition] = {
    "not_null": QualityRuleTypeDefinition(
        rule_type="not_null",
        display_name="Has data",
        description="Checks that the selected asset has a non-zero size signal.",
        supported=True,
        config_schema={"type": "object", "properties": {}, "required": []},
    ),
    "freshness": QualityRuleTypeDefinition(
        rule_type="freshness",
        display_name="Freshness",
        description="Checks that the asset was updated within the configured window.",
        supported=True,
        config_schema={
            "type": "object",
            "properties": {
                "max_age_hours": {
                    "type": "number",
                    "title": "Maximum age",
                    "description": "Maximum allowed asset age in hours.",
                    "minimum": 1,
                    "default": 24,
                }
            },
            "required": ["max_age_hours"],
        },
    ),
    "row_count_delta": QualityRuleTypeDefinition(
        rule_type="row_count_delta",
        display_name="Row count range",
        description="Checks that a data table row count stays within configured bounds.",
        supported=True,
        config_schema={
            "type": "object",
            "properties": {
                "min": {
                    "type": "integer",
                    "title": "Minimum rows",
                    "description": "Lowest acceptable row count.",
                    "minimum": 0,
                },
                "max": {
                    "type": "integer",
                    "title": "Maximum rows",
                    "description": "Highest acceptable row count.",
                    "minimum": 0,
                },
            },
            "required": [],
        },
    ),
    "unique": QualityRuleTypeDefinition(
        rule_type="unique",
        display_name="Unique values",
        description="Checks that a selected table column has no duplicate non-null values.",
        supported=True,
        config_schema={
            "type": "object",
            "properties": {
                "column": {
                    "type": "string",
                    "title": "Column",
                    "description": "Data table column that must be unique.",
                    "minLength": 1,
                }
            },
            "required": ["column"],
        },
    ),
    "range": QualityRuleTypeDefinition(
        rule_type="range",
        display_name="Value range",
        description="Checks that a selected numeric, date, or timestamp column stays in bounds.",
        supported=True,
        config_schema={
            "type": "object",
            "properties": {
                "column": {
                    "type": "string",
                    "title": "Column",
                    "description": "Numeric, date, or timestamp column to validate.",
                    "minLength": 1,
                },
                "min": {
                    "type": "string",
                    "title": "Minimum",
                    "description": "Lowest acceptable value.",
                },
                "max": {
                    "type": "string",
                    "title": "Maximum",
                    "description": "Highest acceptable value.",
                },
            },
            "required": ["column"],
        },
    ),
    "regex": QualityRuleTypeDefinition(
        rule_type="regex",
        display_name="Pattern match",
        description="Checks sampled non-null text values against a regular expression.",
        supported=True,
        config_schema={
            "type": "object",
            "properties": {
                "column": {
                    "type": "string",
                    "title": "Column",
                    "description": "Text-like data table column to validate.",
                    "minLength": 1,
                },
                "pattern": {
                    "type": "string",
                    "title": "Pattern",
                    "description": "Regular expression that each sampled value must fully match.",
                    "minLength": 1,
                    "maxLength": 512,
                },
            },
            "required": ["column", "pattern"],
        },
    ),
    "referential_integrity": QualityRuleTypeDefinition(
        rule_type="referential_integrity",
        display_name="Referential integrity",
        description="Checks source-column values against a scoped target table column.",
        supported=True,
        config_schema={
            "type": "object",
            "properties": {
                "column": {
                    "type": "string",
                    "title": "Source column",
                    "description": "Source data table column to check.",
                    "minLength": 1,
                },
                "target_table_id": {
                    "type": "string",
                    "format": "uuid",
                    "title": "Target table",
                    "description": "Target data table in the same project and tenant.",
                },
                "target_column": {
                    "type": "string",
                    "title": "Target column",
                    "description": "Target data table column containing allowed values.",
                    "minLength": 1,
                },
            },
            "required": ["column", "target_table_id", "target_column"],
        },
    ),
    "custom_sql": QualityRuleTypeDefinition(
        rule_type="custom_sql",
        display_name="Custom SQL",
        description="Runs governed read-only SQL that returns violation rows.",
        supported=True,
        config_schema={
            "type": "object",
            "properties": {
                "sql": {
                    "type": "string",
                    "format": "textarea",
                    "title": "SQL",
                    "description": (
                        "Single SELECT statement over project data tables. "
                        "Returned rows are violations."
                    ),
                    "minLength": 1,
                    "maxLength": 20000,
                },
                "timeout_ms": {
                    "type": "integer",
                    "title": "Timeout",
                    "description": "Statement timeout in milliseconds.",
                    "minimum": 100,
                    "maximum": 30000,
                    "default": 5000,
                },
            },
            "required": ["sql"],
        },
    ),
}


def quality_rule_type_definitions() -> list[QualityRuleTypeDefinition]:
    return [
        RULE_TYPE_DEFINITIONS[rule_type]
        for rule_type in RULE_TYPES
        if rule_type in RULE_TYPE_DEFINITIONS
    ]


def quality_rule_type_names() -> list[str]:
    return list(RULE_TYPES)


@router.get("/types", response_model=QualityRuleTypeDefinitionsResponse)
def list_rule_type_definitions(
    _admin: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> QualityRuleTypeDefinitionsResponse:
    """Rule type catalog for admin form builders."""
    return QualityRuleTypeDefinitionsResponse(rule_types=quality_rule_type_definitions())
