"""Tests for relationship read-model storage maintenance."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from backend.modules.ontology.read_models.maintenance import (
    RelationshipReadModelChurn,
    maintain_entity_relationship_read_model,
)
from backend.tests.support.recorded_sql import analyze_call, recorded_statement


class _RecordingSession:
    def __init__(self, dialect_name: str) -> None:
        self._bind = SimpleNamespace(dialect=SimpleNamespace(name=dialect_name))
        self.dialect = self._bind.dialect
        self.statements: list[str] = []

    def get_bind(self) -> Any:
        return self._bind

    def execute(self, statement: Any, params: object | None = None) -> None:
        self.statements.append(recorded_statement(statement, params))


def test_relationship_read_model_maintenance_skips_without_churn() -> None:
    session = _RecordingSession("postgresql")

    maintained = maintain_entity_relationship_read_model(
        session,  # type: ignore[arg-type]
        churn=RelationshipReadModelChurn(),
    )

    assert maintained is False
    assert session.statements == []


def test_relationship_read_model_maintenance_skips_small_postgres_churn() -> None:
    session = _RecordingSession("postgresql")

    maintained = maintain_entity_relationship_read_model(
        session,  # type: ignore[arg-type]
        churn=RelationshipReadModelChurn(inserted=10, updated=2, deleted=1),
    )

    assert maintained is False
    assert session.statements == []


def test_relationship_read_model_maintenance_analyzes_large_insert_churn() -> None:
    session = _RecordingSession("postgresql")

    maintained = maintain_entity_relationship_read_model(
        session,  # type: ignore[arg-type]
        churn=RelationshipReadModelChurn(inserted=50_000, updated=0, deleted=0),
    )

    assert maintained is True
    assert session.statements == [analyze_call("entity_relationships")]


def test_relationship_read_model_maintenance_never_reindexes_inline() -> None:
    """Large update/delete churn refreshes planner stats only.

    REINDEX TABLE on the shared relationships table takes exclusive locks
    and rebuilds every project's indexes; one mapping's churn must not do
    that inline.
    """

    session = _RecordingSession("postgresql")

    maintained = maintain_entity_relationship_read_model(
        session,  # type: ignore[arg-type]
        churn=RelationshipReadModelChurn(inserted=100, updated=50_000, deleted=0),
    )

    assert maintained is True
    assert session.statements == [analyze_call("entity_relationships")]


def test_relationship_read_model_maintenance_uses_analyze_for_non_postgres() -> None:
    session = _RecordingSession("sqlite")

    maintained = maintain_entity_relationship_read_model(
        session,  # type: ignore[arg-type]
        churn=RelationshipReadModelChurn(updated=1),
    )

    assert maintained is True
    assert session.statements == ['ANALYZE "entity_relationships"']
