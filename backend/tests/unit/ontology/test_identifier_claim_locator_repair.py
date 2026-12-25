"""Identifier-claim source locator repair tests."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.models.assets.edges import AssetEdge
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim, IdentityNamespace
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.identifier_claims.locator_repair import (
    _missing_locator_summary_sql,
    _missing_locator_top_sql,
    _repair_missing_locator_sql,
    missing_identifier_claim_locator_health,
    repair_missing_identifier_claim_locators_for_project,
)

pytestmark = pytest.mark.usefixtures("acting_admin")


def test_repair_missing_identifier_claim_locators_from_lineage_edge(
    db_session: Session,
    project: Project,
) -> None:
    namespace = _namespace(db_session, project)
    entity = _entity(db_session, project)
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Authors",
        pg_table_name=f"authors_{uuid.uuid4().hex}",
        source_filename="authors.csv",
        columns=[{"name": "orcid", "type": "TEXT"}],
    )
    db_session.add(table)
    db_session.flush()
    source_asset_id = table.id
    claim = _claim(
        db_session,
        project,
        namespace=namespace,
        entity=entity,
        source_asset_kind="datatable",
        source_asset_id=source_asset_id,
        source_locator=None,
    )
    db_session.add(
        AssetEdge(
            tenant_id=project.tenant_id,
            upstream_kind="datatable",
            upstream_id=source_asset_id,
            downstream_kind="entity",
            downstream_id=entity.id,
            edge_type="produces",
            locator={"row_key": "row-1", "cell": {"column": "orcid"}},
        )
    )
    db_session.commit()

    before = missing_identifier_claim_locator_health(db_session, project=project, limit=10)
    repaired = repair_missing_identifier_claim_locators_for_project(
        db_session,
        project=project,
        actor_id=None,
    )
    db_session.commit()
    after = missing_identifier_claim_locator_health(db_session, project=project, limit=10)
    refreshed = db_session.get(EntityIdentifierClaim, claim.id)

    assert before["summary"] == {
        "missing_source_locator_claims": 1,
        "edge_repairable_claims": 1,
        "unrepairable_claims": 0,
    }
    assert repaired == 1
    assert after["summary"] == {
        "missing_source_locator_claims": 0,
        "edge_repairable_claims": 0,
        "unrepairable_claims": 0,
    }
    assert refreshed is not None
    assert refreshed.source_locator == {"row_key": "row-1", "cell": {"column": "orcid"}}
    assert refreshed.metadata_json["source_locator_repaired_from"] == "asset_edge"


def test_missing_identifier_claim_locator_health_reports_unrepairable_claims(
    db_session: Session,
    project: Project,
) -> None:
    namespace = _namespace(db_session, project)
    entity = _entity(db_session, project)
    _claim(
        db_session,
        project,
        namespace=namespace,
        entity=entity,
        source_asset_kind="document",
        source_asset_id=uuid.uuid4(),
        source_locator=None,
    )
    db_session.commit()

    health = missing_identifier_claim_locator_health(db_session, project=project, limit=10)
    repaired = repair_missing_identifier_claim_locators_for_project(
        db_session,
        project=project,
        actor_id=None,
    )

    assert health["summary"] == {
        "missing_source_locator_claims": 1,
        "edge_repairable_claims": 0,
        "unrepairable_claims": 1,
    }
    assert health["top"] == [
        {
            "entity_type": "author",
            "namespace": "orcid",
            "missing_source_locator_claims": 1,
            "edge_repairable_claims": 0,
        }
    ]
    assert repaired == 0


def test_missing_locator_queries_materialize_missing_claims_first() -> None:
    for sql in (
        _missing_locator_summary_sql(),
        _missing_locator_top_sql(),
        _repair_missing_locator_sql(),
    ):
        assert "missing_claims AS MATERIALIZED" in sql
        assert sql.index("FROM entity_identifier_claims claim") < sql.index("JOIN entities entity")
        assert "FROM missing_claims claim\n            JOIN entities entity" in sql


def _namespace(session: Session, project: Project) -> IdentityNamespace:
    namespace = session.exec(
        select(IdentityNamespace).where(
            IdentityNamespace.tenant_id == project.tenant_id,
            IdentityNamespace.name == "orcid",
        )
    ).one_or_none()
    if namespace is None:
        namespace = IdentityNamespace(
            tenant_id=project.tenant_id, name="orcid", display_name="ORCID"
        )
        session.add(namespace)
        session.flush()
    return namespace


def _entity(session: Session, project: Project) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="Active Author",
        aliases=[],
        properties={},
        mention_count=1,
    )
    session.add(entity)
    session.flush()
    return entity


def _claim(
    session: Session,
    project: Project,
    *,
    namespace: IdentityNamespace,
    entity: Entity,
    source_asset_kind: str,
    source_asset_id: uuid.UUID,
    source_locator: dict | None,
) -> EntityIdentifierClaim:
    claim = EntityIdentifierClaim(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_id=entity.id,
        entity_type_name=entity.entity_type,
        namespace_id=namespace.id,
        namespace_name=namespace.name,
        raw_value="0000-0001-0000-0001",
        normalized_value="0000-0001-0000-0001",
        source_asset_kind=source_asset_kind,
        source_asset_id=source_asset_id,
        source_locator=source_locator,
        validation_status="valid",
    )
    session.add(claim)
    session.flush()
    return claim
