"""Historical access evidence cannot reactivate retired runtime enforcement."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from sqlmodel import SQLModel

from backend.core.project_branches.contract_tables import (
    MAIN_ONLY_PROJECT_CHILD_TABLES,
    MAIN_ONLY_PROJECT_TABLES,
)
from backend.models.registry import register_models

pytestmark = pytest.mark.contract
_BACKEND = Path(__file__).resolve().parents[3]
_RETIRED_TABLES = {
    "principal_subject_bindings",
    "subject_identity_rules",
    "subject_scope_policies",
    "subject_assignments",
    "subject_reconciliation_runs",
    "access_markings",
    "access_marking_authorities",
    "access_marking_eligibilities",
    "access_marking_assignments",
    "asset_audience_policies",
    "asset_audience_grants",
}
_RETIRED_MODULES = (
    "backend.models.access.subject_scopes",
    "backend.models.access.markings",
    "backend.models.assets.audiences",
    "backend.modules.permissions.subjects",
    "backend.modules.permissions.markings",
    "backend.modules.permissions.audiences",
    "backend.modules.permissions.audience_management",
    "backend.modules.permissions.audience_notifications",
    "backend.modules.ontology.policy_carrier_sql",
    "backend.modules.ontology.relationship_policy_sql",
    "backend.modules.ontology.property_marking_guards",
    "backend.modules.ontology.policies.service",
    "backend.modules.ontology.policies.rendering",
    "backend.modules.ontology.policies.sql_guards",
    "backend.modules.ontology.policies.taint",
    "backend.modules.ontology.policies.caller_dependence",
)


def test_historical_models_never_enter_active_schema_or_branch_ownership() -> None:
    register_models()
    from backend.migrations.legacy_audience_models import AssetAudiencePolicy
    from backend.migrations.legacy_marking_models import AccessMarking
    from backend.migrations.legacy_subject_models import SubjectAssignment

    for historical in (AssetAudiencePolicy, AccessMarking, SubjectAssignment):
        assert historical.metadata is not SQLModel.metadata
    assert not _RETIRED_TABLES.intersection(SQLModel.metadata.tables)
    assert not _RETIRED_TABLES.intersection(MAIN_ONLY_PROJECT_TABLES)
    assert not _RETIRED_TABLES.intersection(MAIN_ONLY_PROJECT_CHILD_TABLES)


def test_production_cannot_import_retired_enforcement_or_historical_models() -> None:
    violations = []
    for path in _BACKEND.rglob("*.py"):
        relative = path.relative_to(_BACKEND)
        if {"tests", "migrations", "__pycache__"}.intersection(relative.parts):
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            modules = []
            if isinstance(node, ast.ImportFrom) and node.module:
                modules = [node.module]
            elif isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            for module in modules:
                if module.startswith((*_RETIRED_MODULES, "backend.migrations.legacy_")):
                    violations.append(f"{relative}:{node.lineno}: {module}")
    assert not violations, "\n".join(violations)
    for module in _RETIRED_MODULES:
        path = _BACKEND.parent.joinpath(*module.split("."))
        assert not path.with_suffix(".py").exists()
        assert not (path / "__init__.py").exists()


def test_conversion_vocabulary_remains_stable() -> None:
    from backend.core.authz.capabilities import Capability
    from backend.modules.ontology.policies import ONTOLOGY_POLICY_KEY

    assert ONTOLOGY_POLICY_KEY == "__lodge_policy__"
    assert Capability.ONTOLOGY_SUBJECT_SCOPE_BYPASS.value == "ontology.subject_scope.bypass"
    assert Capability.ONTOLOGY_RESTRICTED_READ.value == "ontology.restricted.read"
    assert Capability.ONTOLOGY_SENSITIVE_READ.value == "ontology.sensitive.read"
