"""Contracts for the row-bundled relationship ledger."""

from __future__ import annotations

import uuid
from importlib import import_module

import pytest

from backend.models.knowledge.tabular_relationship_assertions import (
    RELATIONSHIP_EVIDENCE_VIEW_SQL,
)
from backend.models.knowledge.tabular_relationship_bundles import RELATIONSHIP_EDGES_VIEW_SQL
from backend.modules.ontology.tabular_mapping.materialization.relationship_bundles import (
    stable_bundled_relationship_id,
)


def test_bundled_relationship_identity_is_stable_and_scope_specific() -> None:
    values = {
        "tenant_id": uuid.UUID("11111111-1111-1111-1111-111111111111"),
        "project_id": uuid.UUID("22222222-2222-2222-2222-222222222222"),
        "project_branch_id": None,
        "from_entity_id": uuid.UUID("33333333-3333-3333-3333-333333333333"),
        "to_entity_id": uuid.UUID("44444444-4444-4444-4444-444444444444"),
        "relationship_type": "plays_for",
    }
    assert stable_bundled_relationship_id(**values) == uuid.UUID(
        "5300c060-782c-5ace-a806-6b9bde9eb7bb"
    )
    assert stable_bundled_relationship_id(
        **{**values, "project_branch_id": uuid.uuid4()}
    ) != stable_bundled_relationship_id(**values)


def test_logical_edge_view_normalizes_legacy_json_to_jsonb() -> None:
    assert "relationship.properties::jsonb" in RELATIONSHIP_EDGES_VIEW_SQL
    assert "jsonb_build_object(" in RELATIONSHIP_EDGES_VIEW_SQL
    assert ")::json," not in RELATIONSHIP_EDGES_VIEW_SQL
    assert "GROUP BY relationship_id" in RELATIONSHIP_EDGES_VIEW_SQL
    assert "bool_or(valid_from IS NULL)" in RELATIONSHIP_EDGES_VIEW_SQL
    assert "bool_or(valid_to IS NULL)" in RELATIONSHIP_EDGES_VIEW_SQL
    assert "FROM entities target_entity" in RELATIONSHIP_EDGES_VIEW_SQL
    assert "target_entity.tenant_id IS NOT DISTINCT FROM bundle.tenant_id" in (
        RELATIONSHIP_EDGES_VIEW_SQL
    )
    assert "target_entity.project_id = bundle.project_id" in RELATIONSHIP_EDGES_VIEW_SQL
    assert "target_entity.id = observation.target_entity_id" in RELATIONSHIP_EDGES_VIEW_SQL


def test_bundled_views_resolve_stable_source_rows_across_projection_reruns() -> None:
    """A rerun may replace a bundle while retaining its source contribution."""

    assert "source_row.projection_run_id = bundle.projection_run_id" not in (
        RELATIONSHIP_EDGES_VIEW_SQL
    )
    assert "source_row.projection_run_id = bundle.projection_run_id" not in (
        RELATIONSHIP_EVIDENCE_VIEW_SQL
    )


def test_view_refresh_migration_reuses_corrected_definitions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration = import_module(
        "backend.migrations.versions.0521_bundled_relationship_view_source_rows"
    )
    statements: list[str] = []
    monkeypatch.setattr(migration.op, "execute", statements.append)

    migration.upgrade()

    assert statements == [RELATIONSHIP_EVIDENCE_VIEW_SQL, migration.RELATIONSHIP_EDGES_VIEW_SQL]


def test_logical_evidence_preserves_single_and_multi_column_locators() -> None:
    assert RELATIONSHIP_EVIDENCE_VIEW_SQL.count("        || CASE") == 2
    assert (
        "WHEN jsonb_array_length(relationship_mapping.config->'source_columns') = 1"
        in RELATIONSHIP_EVIDENCE_VIEW_SQL
    )
    assert "'cell', jsonb_build_object(" in RELATIONSHIP_EVIDENCE_VIEW_SQL
    assert (
        "WHEN jsonb_array_length(relationship_mapping.config->'source_columns') > 1"
        in RELATIONSHIP_EVIDENCE_VIEW_SQL
    )
    assert (
        "jsonb_build_object('columns', relationship_mapping.config->'source_columns')"
        in RELATIONSHIP_EVIDENCE_VIEW_SQL
    )


def test_migration_downgrade_refuses_to_drop_bundled_edges(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration = import_module("backend.migrations.versions.0508_tabular_relationship_bundles")

    class _Connection:
        @staticmethod
        def scalar(_statement: object) -> bool:
            return True

    monkeypatch.setattr(migration.op, "get_bind", lambda: _Connection())
    monkeypatch.setattr(
        migration.op,
        "execute",
        lambda _statement: pytest.fail("unsafe downgrade started dropping schema"),
    )

    with pytest.raises(RuntimeError, match="bundled relationship evidence"):
        migration.downgrade()
