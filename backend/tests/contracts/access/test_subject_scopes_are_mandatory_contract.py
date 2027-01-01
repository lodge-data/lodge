"""Ontology reads use governed sessions and canonical operation admission."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract

_ROOT = Path(__file__).resolve().parents[4]
_BACKEND = _ROOT / "backend"

_DIRECT_ENTITY_READS = {
    "api/network/entities.py": ("get_entity_detail", "get_neighbors"),
    "api/network/entity_timeseries.py": ("get_entity_timeseries_snapshot",),
    "api/ontology/entities.py": ("get_entity",),
    "api/ontology/entity_lifecycle.py": ("entity_lifecycle",),
    "api/ontology/entity_operations.py": ("entity_operations",),
    "api/ontology/entity_provenance.py": ("get_entity_property_provenance",),
    "api/ontology/entity_relationships.py": ("get_entity_relationships",),
    "api/ontology/relationship_detail.py": ("get_relationship",),
}


def _called_names(path: Path, function_name: str) -> set[str]:
    tree = ast.parse(path.read_text())
    function = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == function_name
    )
    return {
        node.func.id
        for node in ast.walk(function)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }


def test_direct_uuid_reads_use_governed_sessions() -> None:
    """Every endpoint reads on the shared RLS-governed session boundary."""
    missing = [
        f"backend/{relative}:{function}"
        for relative, functions in _DIRECT_ENTITY_READS.items()
        for function in functions
        if "get_session" not in _called_names(_BACKEND / relative, function)
    ]
    assert not missing, f"Direct ontology reads bypass the governed session: {missing}"


def test_central_entity_and_relationship_reads_apply_operation_admission() -> None:
    required = {
        "modules/ontology/entity_visibility.py": "operation_admitted_sql",
        "modules/ontology/read_models/revision_relationship_candidates.py": (
            "operation_admitted_sql"
        ),
        "modules/ontology/read_models/revision_relationship_rows.py": (
            "canonical_relationship_ctes_sql("
        ),
        "modules/ontology/read_models/revision_entity_relationship_windows.py": (
            "canonical_relationship_ctes_sql("
        ),
        "modules/ontology/read_models/revision_entity_relationship_window.py": (
            "canonical_relationship_windows_for_entities("
        ),
        "api/files/access.py": "hidden_ids",
        "core/network/projections/gated_counts.py": "required_operations",
        "api/graphql_gateway/queries.py": "active_entities_for_project",
        "modules/managed_pipelines/ontology_operation_runtime.py": "operation_admitted_sql",
    }
    missing = [
        f"backend/{relative}"
        for relative, marker in required.items()
        if marker not in (_BACKEND / relative).read_text()
    ]
    assert not missing, f"Readers bypass canonical record admission: {missing}"


def test_identity_evidence_changes_invalidate_authorization_rows_transactionally() -> None:
    migration = (_BACKEND / "migrations/versions/0472_subject_scope_policies.py").read_text()
    bulk_migration = (
        _BACKEND / "migrations/versions/0504_bulk_identifier_claim_assignments.py"
    ).read_text()
    registry = (_BACKEND / "core/ontology/registry/core.py").read_text()
    assert "trg_entities_invalidate_subject_assignments" in migration
    assert "(OLD.properties -> rule.property_name)::jsonb" in migration
    assert "trg_identifier_claims_sync_subject_assignments" in migration
    assert "rebuild_identifier_claim_subject_assignments" in migration
    assert "REFERENCING NEW TABLE AS new_identifier_claims" in bulk_migration
    assert "DELETE FROM subject_assignments assignment" in bulk_migration
    assert "claim.project_branch_id" in bulk_migration
    assert "claim.created_at DESC, claim.id DESC" in bulk_migration
    assert (
        "CREATE OR REPLACE FUNCTION rebuild_identifier_claim_subject_assignments" in bulk_migration
    )
    assert "JOIN entity_identifier_claims claim" in bulk_migration
    assert "rule.active IS TRUE" in bulk_migration
    merge = registry[registry.index("def merge_entity(") :]
    assert merge.index("session.flush()") < merge.index(
        "_sync_typed_property_values(session, entity)"
    )


def test_scoped_agents_use_governed_sdk_calls_with_shell() -> None:
    delegation = (_BACKEND / "core/agent/delegation.py").read_text()
    query_tool = (_BACKEND / "core/agent/ontology_query_tool.py").read_text()
    assert "_PARTIAL_VISIBILITY_TOOLS" in delegation
    authority = (_BACKEND / "core/agent/authorized_tools.py").read_text()
    assert 'shell_allowed="agent.shell.use" in capabilities' in delegation
    assert "raw_tool_allowed" in authority
    assert "caller_misses_only_private_items" in authority
    assert 'operation="agent"' in query_tool
