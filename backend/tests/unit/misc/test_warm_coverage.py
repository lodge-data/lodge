"""Behavioral and observability proofs for durable warm-coverage certificates."""

from __future__ import annotations

import logging
import uuid

import pytest
from sqlalchemy import event
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.claims import claims as claim_service
from backend.modules.ontology.identity_resolution.claims import warm_coverage
from backend.tests.unit.ontology.claims_set_based_test_helpers import (
    bump_claim_coverage_generation,
    seed_stale_projection_with_legacy_claim,
)


def test_warm_claim_coverage_logs_bounded_success_telemetry(
    db_session: Session,
    project: Project,
    caplog: pytest.LogCaptureFixture,
) -> None:
    seed_stale_projection_with_legacy_claim(db_session, project=project)

    caplog.clear()
    with caplog.at_level(logging.INFO):
        inserted = claim_service.backfill_identifier_claims_for_project(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="warm_game",
            configured_namespaces=("gameid",),
        )

    assert inserted == 0
    assert "warm coverage state=start" in caplog.text
    assert "warm coverage result=covered reason=covered" in caplog.text
    assert "claims=1 entities=1" in caplog.text


def test_warm_claim_coverage_reuses_and_invalidates_certificate(
    db_session: Session,
    project: Project,
    caplog: pytest.LogCaptureFixture,
) -> None:
    entity, _claim = seed_stale_projection_with_legacy_claim(db_session, project=project)

    claim_service.backfill_identifier_claims_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="warm_game",
        configured_namespaces=("gameid",),
    )
    db_session.commit()

    statements: list[str] = []

    def record_statement(
        _connection: object,
        _cursor: object,
        statement: str,
        _parameters: object,
        _context: object,
        _executemany: bool,
    ) -> None:
        statements.append(statement)

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", record_statement)
    try:
        caplog.clear()
        with caplog.at_level(logging.INFO):
            inserted = claim_service.backfill_identifier_claims_for_project(
                db_session,
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type_name="warm_game",
                configured_namespaces=("gameid",),
            )
    finally:
        event.remove(bind, "before_cursor_execute", record_statement)

    assert inserted == 0
    assert "warm coverage result=covered reason=certificate" in caplog.text
    assert not any("FROM entity_identifier_claims claim" in sql for sql in statements)

    entity.source_locator = {"row_key": "changed-after-certificate"}
    db_session.add(entity)
    db_session.commit()
    bump_claim_coverage_generation(db_session, project_id=project.id)

    caplog.clear()
    with caplog.at_level(logging.INFO):
        claim_service.backfill_identifier_claims_for_project(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="warm_game",
            configured_namespaces=("gameid",),
        )

    assert "reason=certificate" not in caplog.text
    assert "warm coverage result=miss reason=inexact_claim" in caplog.text


def test_claim_coverage_generation_fences_certificate_storage(
    db_session: Session,
    project: Project,
) -> None:
    _entity, claim = seed_stale_projection_with_legacy_claim(db_session, project=project)
    params = {
        "project_id": project.id,
        "project_branch_id": None,
        "tenant_id": project.tenant_id,
        "entity_type_name": "warm_game",
        "namespace_id": claim.namespace_id,
        "namespace_name": claim.namespace_name,
    }

    generation = warm_coverage.claim_coverage_generation(db_session, params=params)

    assert isinstance(generation, int)
    assert warm_coverage.store_exact_warm_claim_coverage(
        db_session,
        params=params,
        coverage_generation=generation,
        claim_count=1,
        entity_count=1,
    )
    assert not warm_coverage.store_exact_warm_claim_coverage(
        db_session,
        params=params,
        coverage_generation=generation + 1,
        claim_count=1,
        entity_count=1,
    )


def test_warm_claim_coverage_logs_exact_miss_reason(
    db_session: Session,
    project: Project,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _entity, claim = seed_stale_projection_with_legacy_claim(db_session, project=project)
    claim.source_locator = {"row_key": "corrupt"}
    db_session.add(claim)
    db_session.commit()

    caplog.clear()
    with caplog.at_level(logging.INFO):
        inserted = claim_service.backfill_identifier_claims_for_project(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="warm_game",
            configured_namespaces=("gameid",),
        )

    assert inserted == 0
    assert "warm coverage result=miss reason=inexact_claim" in caplog.text
    assert "claims=1 entities=1" in caplog.text


def test_warm_claim_coverage_logs_duplicate_reason(
    db_session: Session,
    project: Project,
    caplog: pytest.LogCaptureFixture,
) -> None:
    entity, claim = seed_stale_projection_with_legacy_claim(db_session, project=project)
    duplicate_values = claim.model_dump()
    duplicate_values["id"] = uuid.uuid4()
    uncovered_values = entity.model_dump()
    uncovered_values.update(
        {
            "id": uuid.uuid4(),
            "canonical_name": "Uncovered game",
            "source_identity_key": "uncovered-game",
        }
    )
    db_session.add_all([EntityIdentifierClaim(**duplicate_values), Entity(**uncovered_values)])
    db_session.commit()

    caplog.clear()
    with caplog.at_level(logging.INFO):
        inserted = claim_service.backfill_identifier_claims_for_project(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="warm_game",
            configured_namespaces=("gameid",),
        )

    assert inserted == 1
    assert "warm coverage result=miss reason=duplicate_claim" in caplog.text
    assert "claims=2 entities=2" in caplog.text
