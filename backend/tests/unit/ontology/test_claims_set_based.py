from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim, IdentityNamespace
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.identity_resolution.claims import claims as claim_service
from backend.tests.unit.ontology.claims_set_based_test_helpers import (
    bump_claim_coverage_generation,
    seed_stale_projection_with_legacy_claim,
)


def _tabular_identity_mapping(
    session: Session,
    *,
    project: Project,
    entity_type: str,
    column: str,
) -> TabularOntologyMapping:
    datatable = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=f"{entity_type} source",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": column, "type": "TEXT"}],
        storage_format="postgres",
    )
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=datatable.id,
        version=1,
        status="active",
        name=f"{entity_type} mapping",
        schema_fingerprint=uuid.uuid4().hex,
        mapping_config={
            "entity_type": entity_type,
            "identity_columns": [column],
            "property_mappings": [
                {"property": column, "column": column, "type": "string"}
            ],
        },
    )
    session.add_all([datatable, mapping])
    session.commit()
    return mapping


def _completed_mapping_projection(
    session: Session,
    *,
    project: Project,
    mapping: TabularOntologyMapping,
    project_branch_id: uuid.UUID | None = None,
) -> OntologyProjectionRun:
    projection = OntologyProjectionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=project_branch_id,
        source_asset_kind="datatable",
        source_asset_id=mapping.datatable_id,
        projector_id=f"test-{mapping.id}",
        write_scope=f"test-{mapping.id}",
        status="completed",
        completed_at=datetime.now(timezone.utc) + timedelta(hours=1),
        metadata_json={
            "mapping_id": str(mapping.id),
            "schema_fingerprint": mapping.schema_fingerprint,
        },
    )
    session.add(projection)
    session.commit()
    return projection


def test_bulk_claim_insert_stamps_branch_and_python_defaults(
    db_session: Session,
    project: Project,
) -> None:
    mapping = _tabular_identity_mapping(
        db_session,
        project=project,
        entity_type="basketball_game",
        column="gameid",
    )
    main_projection = _completed_mapping_projection(
        db_session, project=project, mapping=mapping
    )
    materialized_at = datetime.now(timezone.utc)
    main_entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="basketball_game",
        canonical_name="Main game",
        properties={
            "gameid": "MAIN-42",
            "_tabular": {
                "identity": {"gameid": "MAIN-42"},
                "mapping_id": str(mapping.id),
            },
        },
        source_mapping_id=mapping.id,
        source_identity_key="main-42",
        projection_run_id=main_projection.id,
        created_at=materialized_at,
        updated_at=materialized_at,
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"claims-{uuid.uuid4()}",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add_all([main_entity, branch])
    db_session.commit()

    namespace = IdentityNamespace(
        tenant_id=project.tenant_id,
        name="gameid",
        display_name="Game ID",
    )
    db_session.add(namespace)
    db_session.commit()

    with selected_branch_scope(branch.id):
        branch_projection = _completed_mapping_projection(
            db_session,
            project=project,
            mapping=mapping,
            project_branch_id=branch.id,
        )
        entity = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="basketball_game",
            canonical_name="Branch publication",
            properties={
                "gameid": " GAME   42 ",
                "_tabular": {
                    "identity": {"gameid": " GAME   42 "},
                    "mapping_id": str(mapping.id),
                },
            },
            source_mapping_id=mapping.id,
            source_identity_key="game-42",
            projection_run_id=branch_projection.id,
            created_at=materialized_at,
            updated_at=materialized_at,
        )
        db_session.add(entity)
        db_session.flush()
        change = db_session.exec(
            select(ProjectBranchChange)
            .where(col(ProjectBranchChange.branch_id) == branch.id)
            .where(col(ProjectBranchChange.resource_kind) == "entity")
            .where(col(ProjectBranchChange.resource_id) == entity.id)
            .execution_options(include_all_project_branches=True)
        ).one()
        change.logical_resource_id = main_entity.id
        change.change_type = "updated"
        db_session.add(change)
        db_session.commit()
        assert (
            claim_service.backfill_identifier_claims_for_project(
                db_session,
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type_name="basketball_game",
                configured_namespaces=("gameid",),
            )
            == 1
        )
        db_session.commit()
        claim = db_session.exec(
            select(EntityIdentifierClaim)
            .where(col(EntityIdentifierClaim.entity_id) == entity.id)
            .execution_options(include_all_project_branches=True)
        ).one()
        visible_claims = db_session.exec(
            select(EntityIdentifierClaim)
            .where(col(EntityIdentifierClaim.project_id) == project.id)
            .where(col(EntityIdentifierClaim.entity_type_name) == "basketball_game")
            .execution_options(include_all_project_branches=True)
        ).all()

    assert claim.tenant_id == project.tenant_id
    assert claim.project_branch_id == branch.id
    assert claim.id is not None
    assert claim.created_at is not None
    assert claim.updated_at is not None
    assert claim.raw_value == " GAME   42 "
    assert claim.normalized_value == "game 42"
    assert claim.metadata_json == {
        "source": "entity.properties.contract_identity",
        "source_path": "_tabular.identity.gameid",
    }
    assert [visible_claim.entity_id for visible_claim in visible_claims] == [entity.id]

    assert claim_service.backfill_identifier_claims_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="basketball_game",
        configured_namespaces=("gameid",),
    ) == 1
    db_session.commit()
    main_claim = db_session.exec(
        select(EntityIdentifierClaim).where(
            col(EntityIdentifierClaim.entity_id) == main_entity.id,
            col(EntityIdentifierClaim.project_branch_id).is_(None),
        )
    ).one()
    assert main_claim.normalized_value == "main-42"


def test_flat_configured_property_fast_path_matches_recursive_fallback(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mapping = _tabular_identity_mapping(
        db_session,
        project=project,
        entity_type="fast_match",
        column="matchid",
    )
    fast_projection = _completed_mapping_projection(
        db_session, project=project, mapping=mapping
    )
    materialized_at = datetime.now(timezone.utc)
    namespace = IdentityNamespace(
        tenant_id=project.tenant_id,
        name="matchid",
        display_name="Match ID",
    )
    fast_entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="fast_match",
        canonical_name="Fast match",
        properties={
            "matchid": " MATCH   7 ",
            "_tabular": {
                "identity": {"matchid": " MATCH   7 "},
                "mapping_id": str(mapping.id),
            },
        },
        source_mapping_id=mapping.id,
        source_identity_key="match-7",
        projection_run_id=fast_projection.id,
        created_at=materialized_at,
        updated_at=materialized_at,
    )
    fallback_entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="fallback_match",
        canonical_name="Fallback match",
        properties={
            "matchid": " MATCH   7 ",
            "_tabular": {"identity": {"matchid": " MATCH   7 "}},
            "nested": {"unrelated": "value"},
        },
    )
    db_session.add_all([namespace, fast_entity, fallback_entity])
    db_session.commit()

    original_entity_scan = claim_service.iter_entity_claim_sources

    def unexpected_entity_scan(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("certified tabular identity must use the set-based path")

    monkeypatch.setattr(claim_service, "iter_entity_claim_sources", unexpected_entity_scan)
    assert claim_service.backfill_identifier_claims_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="fast_match",
        configured_namespaces=("matchid",),
    ) == 1
    monkeypatch.setattr(claim_service, "iter_entity_claim_sources", original_entity_scan)
    assert claim_service.backfill_identifier_claims_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="fallback_match",
        configured_namespaces=("matchid",),
    ) == 1
    db_session.commit()

    claims = db_session.exec(
        select(EntityIdentifierClaim)
        .where(col(EntityIdentifierClaim.entity_id).in_([fast_entity.id, fallback_entity.id]))
        .order_by(col(EntityIdentifierClaim.entity_type_name))
    ).all()
    assert len(claims) == 2
    comparable = [
        (
            claim.namespace_id,
            claim.namespace_name,
            claim.raw_value,
            claim.normalized_value,
            claim.source_asset_kind,
            claim.source_asset_id,
            claim.source_locator,
            claim.source_materialization_id,
            claim.ontology_entity_contribution_id,
            claim.confidence,
            claim.validation_status,
            claim.metadata_json,
        )
        for claim in claims
    ]
    assert comparable[0] == comparable[1]
    assert comparable[0][2:4] == (" MATCH   7 ", "match 7")


def test_identity_column_without_matching_top_level_property_uses_nested_claim(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mapping = _tabular_identity_mapping(
        db_session,
        project=project,
        entity_type="main_game",
        column="gameid",
    )
    mapping.mapping_config = {
        "entity_type": "main_game",
        "identity_columns": ["gameid"],
        "property_mappings": [
            {"property": "source_game_id", "column": "gameid", "type": "string"}
        ],
    }
    db_session.add(mapping)
    db_session.commit()
    projection = _completed_mapping_projection(db_session, project=project, mapping=mapping)
    materialized_at = datetime.now(timezone.utc)
    namespace = IdentityNamespace(
        tenant_id=project.tenant_id,
        name="gameid",
        display_name="Game ID",
    )
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="main_game",
        canonical_name="Main game",
        properties={
            "source_game_id": 42,
            "_tabular": {
                "identity": {"gameid": 42},
                "mapping_id": str(mapping.id),
            },
        },
        source_mapping_id=mapping.id,
        source_identity_key="main-42",
        projection_run_id=projection.id,
        created_at=materialized_at - timedelta(days=1),
        updated_at=materialized_at,
    )
    db_session.add_all([namespace, entity])
    db_session.commit()

    monkeypatch.setattr(
        claim_service,
        "iter_entity_claim_sources",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("certified nested identity must not use the legacy scan")
        ),
    )
    assert claim_service.backfill_identifier_claims_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="main_game",
        configured_namespaces=("gameid",),
    ) == 1
    db_session.commit()
    claim = db_session.exec(
        select(EntityIdentifierClaim).where(col(EntityIdentifierClaim.entity_id) == entity.id)
    ).one()
    assert (claim.raw_value, claim.normalized_value) == ("42", "42")
    assert claim.metadata_json["source_path"] == "_tabular.identity.gameid"


def test_warm_claim_coverage_is_exact_and_fails_closed(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entity, claim = seed_stale_projection_with_legacy_claim(db_session, project=project)
    original_scan = claim_service.iter_entity_claim_sources

    def unexpected_scan(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("exact warm claim coverage must skip the legacy scan")

    monkeypatch.setattr(claim_service, "iter_entity_claim_sources", unexpected_scan)
    assert claim_service.backfill_identifier_claims_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="warm_game",
        configured_namespaces=("gameid",),
    ) == 0

    claim.source_locator = {"row_key": "corrupt"}
    db_session.add(claim)
    db_session.commit()
    bump_claim_coverage_generation(db_session, project_id=project.id)
    with pytest.raises(AssertionError, match="exact warm claim coverage"):
        claim_service.backfill_identifier_claims_for_project(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="warm_game",
            configured_namespaces=("gameid",),
        )
    db_session.rollback()
    db_session.refresh(claim)
    claim.source_locator = entity.source_locator
    duplicate_values = claim.model_dump()
    duplicate_values["id"] = uuid.uuid4()
    duplicate = EntityIdentifierClaim(**duplicate_values)
    db_session.add_all([claim, duplicate])
    db_session.commit()
    bump_claim_coverage_generation(db_session, project_id=project.id)
    with pytest.raises(AssertionError, match="exact warm claim coverage"):
        claim_service.backfill_identifier_claims_for_project(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="warm_game",
            configured_namespaces=("gameid",),
        )
    db_session.rollback()
    db_session.delete(duplicate)
    entity.properties = {
        **entity.properties,
        "_tabular": {
            **entity.properties["_tabular"],
            "identity": {"gameid": "CHANGED-42"},
        },
    }
    entity.updated_at = datetime.now(timezone.utc) + timedelta(seconds=1)
    db_session.add(entity)
    db_session.commit()
    bump_claim_coverage_generation(db_session, project_id=project.id)
    with pytest.raises(AssertionError, match="exact warm claim coverage"):
        claim_service.backfill_identifier_claims_for_project(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="warm_game",
            configured_namespaces=("gameid",),
        )
    db_session.rollback()
    monkeypatch.setattr(claim_service, "iter_entity_claim_sources", original_scan)
