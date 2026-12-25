from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import MagicMock

import pytest
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim, IdentityNamespace
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.claims import claims as claim_service
from backend.tests.unit.ontology.test_claims_set_based import (
    _completed_mapping_projection,
    _tabular_identity_mapping,
)


def test_fallback_claim_batches_flush_at_the_configured_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flushed_sizes: list[int] = []
    pending = [{} for _ in range(claim_service._CLAIM_INSERT_BATCH_SIZE - 1)]
    monkeypatch.setattr(
        claim_service,
        "_flush_claim_batch",
        lambda _session, values: flushed_sizes.append(len(values)),
    )

    claim_service._flush_claim_batch_if_full(object(), pending)

    assert flushed_sizes == []


def test_warm_set_based_orphans_remain_operator_visible(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    session = MagicMock()
    session.exec.return_value = []
    monkeypatch.setattr(claim_service, "seed_identity_namespaces", lambda *_a, **_kw: None)
    monkeypatch.setattr(
        claim_service,
        "configured_namespaces_for_backfill",
        lambda *_a, **_kw: frozenset({"gameid"}),
    )
    monkeypatch.setattr(
        claim_service, "acquire_identifier_claim_overlay_locks", lambda *_a, **_kw: None
    )
    monkeypatch.setattr(
        claim_service, "_revoke_out_of_policy_property_claims", lambda *_a, **_kw: 0
    )
    monkeypatch.setattr(
        claim_service, "try_backfill_flat_configured_property_claims", lambda *_a, **_kw: (0, 1)
    )

    with caplog.at_level(logging.WARNING, logger=claim_service.__name__):
        inserted = claim_service.backfill_identifier_claims_for_project(
            session,
            tenant_id=None,
            project_id=uuid.uuid4(),
            entity_type_name="game",
            configured_namespaces=("gameid",),
        )

    assert inserted == 0
    assert "without 1 missing projection run" in caplog.text


def test_no_claim_mapping_with_mutated_configured_property_falls_back(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mapping = _tabular_identity_mapping(
        db_session,
        project=project,
        entity_type="game",
        column="source_game_id",
    )
    projection = _completed_mapping_projection(db_session, project=project, mapping=mapping)
    materialized_at = datetime.now(timezone.utc)
    namespace = IdentityNamespace(
        tenant_id=project.tenant_id,
        name="court_metrics_game_id",
        display_name="Court Metrics Game ID",
    )
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="game",
        canonical_name="Mutated game",
        properties={
            "source_game_id": "G-9",
            "nested": {"court_metrics_game_id": "CM-9"},
            "_tabular": {
                "identity": {"source_game_id": "G-9"},
                "mapping_id": str(mapping.id),
            },
        },
        source_mapping_id=mapping.id,
        source_identity_key="g-9",
        projection_run_id=projection.id,
        created_at=materialized_at,
        updated_at=projection.completed_at + timedelta(seconds=1),
    )
    db_session.add_all([namespace, entity])
    db_session.commit()

    original_scan = claim_service.iter_entity_claim_sources
    scanned = False

    def observed_scan(*args: Any, **kwargs: Any):
        nonlocal scanned
        scanned = True
        return original_scan(*args, **kwargs)

    monkeypatch.setattr(claim_service, "iter_entity_claim_sources", observed_scan)
    assert (
        claim_service.backfill_identifier_claims_for_project(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="game",
            configured_namespaces=("court_metrics_game_id",),
        )
        == 1
    )
    assert scanned
    claim = db_session.exec(
        select(EntityIdentifierClaim).where(col(EntityIdentifierClaim.entity_id) == entity.id)
    ).one()
    assert claim.metadata_json["source_path"] == "nested.court_metrics_game_id"
