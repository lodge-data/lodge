"""Relationship support audit SQL shape checks."""

from __future__ import annotations

import uuid

import backend.modules.ontology.e2e_path_audit.relationships.support as support_module
from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit.relationships.support import (
    relationship_contribution_integrity,
    relationship_support_distribution,
)


def test_relationship_support_distribution_skips_scope_join_when_integrity_is_clean(
    monkeypatch,
) -> None:
    captured: dict[str, str] = {}
    project = Project(id=uuid.uuid4(), name="Scale audit", tenant_id=None)

    def capture_sql(_session, sql, _project, _extra=None):
        captured["sql"] = sql
        return {
            "total_edges": 0,
            "supported_edges": 0,
            "supported_edges_with_source_asset": 0,
            "supported_edges_missing_source_asset": 0,
            "supported_edges_with_evidence_locator": 0,
            "supported_edges_missing_evidence_locator": 0,
            "supported_edges_with_source_locator": 0,
            "supported_edges_with_lineage_locator": 0,
            "supported_edges_with_any_locator": 0,
            "unsupported_edges": 0,
            "min_support": None,
            "max_support": None,
            "avg_support": None,
            "p50_support": None,
            "p95_support": None,
        }

    monkeypatch.setattr(support_module, "one", capture_sql)

    relationship_support_distribution(
        object(),
        project,
        total_edges=0,
        relationships_are_known_valid=True,
    )

    assert "valid_relationships AS MATERIALIZED" not in captured["sql"]
    assert "JOIN valid_relationships" not in captured["sql"]
    assert "FROM ontology_relationship_evidence c" in captured["sql"]


def test_relationship_support_distribution_keeps_scope_join_when_integrity_is_unknown(
    monkeypatch,
) -> None:
    captured: dict[str, str] = {}
    project = Project(id=uuid.uuid4(), name="Scale audit", tenant_id=None)

    def capture_sql(_session, sql, _project, _extra=None):
        captured["sql"] = sql
        return {}

    monkeypatch.setattr(support_module, "one", capture_sql)

    relationship_support_distribution(
        object(),
        project,
        total_edges=0,
        relationships_are_known_valid=False,
    )

    assert "valid_relationships AS MATERIALIZED" in captured["sql"]
    assert "JOIN valid_relationships" in captured["sql"]


def test_relationship_contribution_integrity_checks_read_model_match(
    monkeypatch,
) -> None:
    captured: dict[str, str] = {}
    project = Project(id=uuid.uuid4(), name="Scale audit", tenant_id=None)

    def capture_sql(_session, sql, _project, _extra=None):
        captured["sql"] = sql
        return {
            "unbound_contributions": 0,
            "missing_relationship_contributions": 0,
            "relationship_read_model_mismatch_contributions": 0,
        }

    monkeypatch.setattr(support_module, "one", capture_sql)

    relationship_contribution_integrity(object(), project)

    assert "c.from_entity_id" in captured["sql"]
    assert "c.to_entity_id" in captured["sql"]
    assert "c.relationship_type" in captured["sql"]
    assert "relationship_read_model_mismatch_contributions" in captured["sql"]
    assert "c.from_entity_id IS DISTINCT FROM r.from_entity_id" in captured["sql"]
    assert "c.to_entity_id IS DISTINCT FROM r.to_entity_id" in captured["sql"]
    assert "c.relationship_type IS DISTINCT FROM r.relationship_type" in captured["sql"]
