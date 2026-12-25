from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim, IdentityNamespace
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.claims import claims as claim_service
from backend.modules.ontology.identity_resolution.claims.source_rows import (
    existing_claim_keys,
    iter_contribution_claim_sources,
    iter_entity_claim_sources,
)


class _CapturingSession:
    def __init__(self) -> None:
        self.statements: list[Any] = []

    def exec(self, statement: Any) -> tuple[()]:
        self.statements.append(statement)
        return ()


def test_entity_claim_source_scan_is_streamed_and_column_projected() -> None:
    session = _CapturingSession()

    assert list(
        iter_entity_claim_sources(
            session,  # type: ignore[arg-type]
            tenant_id=uuid.uuid4(),
            project_id=uuid.uuid4(),
            entity_type_name="person",
        )
    ) == []

    statement = session.statements[0]
    assert statement.get_execution_options()["yield_per"] == 1000
    assert [column.key for column in statement.selected_columns] == [
        "id",
        "entity_type",
        "properties",
        "source_asset_kind",
        "source_asset_id",
        "source_locator",
        "source_materialization_id",
        "projection_run_id",
    ]
    assert {description.get("entity") for description in statement.column_descriptions} == {
        Entity
    }


def test_contribution_claim_source_scan_omits_evidence_and_streams() -> None:
    session = _CapturingSession()

    assert list(
        iter_contribution_claim_sources(
            session,  # type: ignore[arg-type]
            tenant_id=None,
            project_id=uuid.uuid4(),
            entity_type_name=None,
        )
    ) == []

    statement = session.statements[0]
    assert statement.get_execution_options()["yield_per"] == 1000
    assert [column.key for column in statement.selected_columns] == [
        "canonical_entity_id",
        "entity_type",
        "entity_properties",
        "source_asset_kind",
        "source_asset_id",
        "source_locator",
        "source_materialization_id",
        "projection_run_id",
        "id",
    ]
    assert {description.get("entity") for description in statement.column_descriptions} == {
        OntologyEntityContribution
    }


def test_existing_claim_deduplication_scan_uses_only_compact_keys() -> None:
    session = _CapturingSession()

    assert existing_claim_keys(
        session,  # type: ignore[arg-type]
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        entity_type_name="person",
    ) == (set(), set())

    statement = session.statements[0]
    assert statement.get_execution_options()["yield_per"] == 1000
    assert [column.key for column in statement.selected_columns] == [
        "entity_id",
        "namespace_name",
        "normalized_value",
        "ontology_entity_contribution_id",
    ]
    assert {description.get("entity") for description in statement.column_descriptions} == {
        EntityIdentifierClaim
    }


def test_concrete_type_without_identifier_namespaces_skips_source_scans(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="basketball_game",
        canonical_name="Game 1",
        properties={"season": "2026"},
    )
    namespace = IdentityNamespace(
        tenant_id=project.tenant_id,
        name="legacy_game_id",
        display_name="Legacy game ID",
    )
    db_session.add_all([entity, namespace])
    db_session.flush()
    legacy_claim = EntityIdentifierClaim(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_id=entity.id,
        entity_type_name="basketball_game",
        namespace_id=namespace.id,
        namespace_name=namespace.name,
        raw_value="GAME-1",
        normalized_value="game-1",
        metadata_json={"source": "entity.properties"},
    )
    db_session.add(legacy_claim)
    db_session.commit()
    namespace_count_before = len(db_session.exec(select(IdentityNamespace.id)).all())

    def unexpected_scan(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("identifier-free concrete types must not scan source rows")

    monkeypatch.setattr(claim_service, "iter_entity_claim_sources", unexpected_scan)
    monkeypatch.setattr(claim_service, "iter_contribution_claim_sources", unexpected_scan)
    monkeypatch.setattr(claim_service, "publish_and_persist", unexpected_scan)

    assert (
        claim_service.backfill_identifier_claims_for_project(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="basketball_game",
        )
        == 0
    )
    db_session.refresh(legacy_claim)
    assert legacy_claim.revoked_at is None
    assert len(db_session.exec(select(IdentityNamespace.id)).all()) > namespace_count_before


def test_projected_contribution_scan_preserves_claim_lineage_and_deduplication(
    db_session: Session,
    project: Project,
) -> None:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Publication",
        properties={},
    )
    db_session.add(entity)
    db_session.flush()
    contribution = OntologyEntityContribution(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind="document",
        source_asset_id=uuid.uuid4(),
        contribution_key="publication-1",
        extractor_id="test",
        entity_type="publication",
        entity_name="Publication",
        entity_properties={"doi": "https://doi.org/10.1000/PROJECTED"},
        evidence_text="unused-large-evidence",
        canonical_entity_id=entity.id,
        status="projected",
    )
    db_session.add(contribution)
    db_session.commit()

    first = claim_service.backfill_identifier_claims_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="publication",
    )
    second = claim_service.backfill_identifier_claims_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="publication",
    )

    claim = db_session.exec(
        select(EntityIdentifierClaim).where(
            col(EntityIdentifierClaim.ontology_entity_contribution_id) == contribution.id
        )
    ).one()
    assert first == 1
    assert second == 0
    assert claim.entity_id == entity.id
    assert claim.namespace_name == "doi"
    assert claim.normalized_value == "10.1000/projected"
