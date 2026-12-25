from __future__ import annotations

import logging
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim, IdentityNamespace
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.identity_resolution.claims import claims as claim_service


@pytest.mark.parametrize(
    ("literal", "decoded", "sql_text", "exact"),
    [
        ("1", 1, "1", True),
        ("-1", -1, "-1", True),
        ("0", 0, "0", True),
        ("-0", 0, "0", True),
        ("1.00", 1.0, "1.00", False),
        ("-1.00", -1.0, "-1.00", False),
        ("1.5", 1.5, "1.5", True),
        ("-0.5", -0.5, "-0.5", True),
        (
            "123456789012345678901234567890",
            123456789012345678901234567890,
            "123456789012345678901234567890",
            True,
        ),
        ("1e2", 100, "100", True),
        ("1e-2", 0.01, "0.01", True),
        ("1.2300e2", 123.0, "123.00", False),
    ],
)
def test_postgres_numeric_rendering_matches_legacy_decode_only_when_proven(
    db_session: Session,
    literal: str,
    decoded: int | float,
    sql_text: str,
    exact: bool,
) -> None:
    row = db_session.execute(
        text(
            "SELECT CAST(:literal AS jsonb) AS decoded, "
            "CAST(:literal AS jsonb) #>> '{}' AS sql_text"
        ),
        {"literal": literal},
    ).one()

    assert row.decoded == decoded
    assert row.sql_text == sql_text
    assert (str(row.decoded) == row.sql_text) is exact


def _seed_numeric_identity(
    session: Session,
    *,
    project: Project,
    entity_type: str,
    literal: str,
) -> Entity:
    datatable = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=f"{entity_type} source",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "gameid", "type": "NUMBER"}],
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
            "identity_columns": ["gameid"],
            "property_mappings": [
                {"property": "source_game_id", "column": "gameid", "type": "number"}
            ],
        },
    )
    projection = OntologyProjectionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind="datatable",
        source_asset_id=datatable.id,
        projector_id=f"test-{mapping.id}",
        write_scope=f"test-{mapping.id}",
        status="failed",
        completed_at=utcnow() + timedelta(hours=1),
        metadata_json={
            "mapping_id": str(mapping.id),
            "schema_fingerprint": mapping.schema_fingerprint,
        },
    )
    materialized_at = utcnow()
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=entity_type,
        properties={
            "source_game_id": 0,
            "_tabular": {
                "identity": {"gameid": 0},
                "mapping_id": str(mapping.id),
            },
        },
        source_mapping_id=mapping.id,
        source_identity_key=f"{entity_type}-identity",
        projection_run_id=projection.id,
        created_at=materialized_at,
        updated_at=materialized_at,
    )
    namespace = IdentityNamespace(
        tenant_id=project.tenant_id,
        name="gameid",
        display_name="Game ID",
    )
    session.add_all([datatable, mapping, projection, namespace])
    session.commit()
    session.add(entity)
    session.commit()
    session.execute(
        text(
            "UPDATE entities SET properties = jsonb_set(properties::jsonb, "
            "'{_tabular,identity,gameid}', CAST(:literal AS jsonb))::json "
            "WHERE id = :entity_id"
        ),
        {"literal": literal, "entity_id": entity.id},
    )
    session.commit()
    session.expire(entity)
    return entity


def test_canonical_integer_numeric_identity_uses_exact_cold_path(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entity = _seed_numeric_identity(
        db_session,
        project=project,
        entity_type="integer_game",
        literal="123456789012345678901234567890",
    )
    monkeypatch.setattr(
        claim_service,
        "iter_entity_claim_sources",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("canonical integer must use the set-based path")
        ),
    )

    assert (
        claim_service.backfill_identifier_claims_for_project(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="integer_game",
            configured_namespaces=("gameid",),
        )
        == 1
    )
    claim = db_session.exec(
        select(EntityIdentifierClaim).where(col(EntityIdentifierClaim.entity_id) == entity.id)
    ).one()
    assert claim.raw_value == "123456789012345678901234567890"
    assert claim.normalized_value == claim.raw_value
    assert claim.metadata_json["source_path"] == "_tabular.identity.gameid"


def test_decimal_numeric_identity_falls_back_to_legacy_decode(
    db_session: Session,
    project: Project,
    caplog: pytest.LogCaptureFixture,
) -> None:
    entity = _seed_numeric_identity(
        db_session,
        project=project,
        entity_type="decimal_game",
        literal="1.00",
    )
    with caplog.at_level(logging.INFO):
        assert (
            claim_service.backfill_identifier_claims_for_project(
                db_session,
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type_name="decimal_game",
                configured_namespaces=("gameid",),
            )
            == 1
        )
    claim = db_session.exec(
        select(EntityIdentifierClaim).where(col(EntityIdentifierClaim.entity_id) == entity.id)
    ).one()
    assert "path=legacy_fallback reason=uncertified_entity_shape" in caplog.text
    assert claim.raw_value == "1.0"
    assert claim.normalized_value == "1.0"
