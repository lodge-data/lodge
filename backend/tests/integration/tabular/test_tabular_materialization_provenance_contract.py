"""Integration coverage for explicit tabular provenance contracts."""

from __future__ import annotations

import pytest
from sqlmodel import Session, col, select

from backend.models.knowledge.identity_resolution import EntityIdentifierClaim
from backend.models.projects.projects import Project
from backend.modules.ontology.tabular_mapping import (
    MappingValidationError,
    materialize_tabular_ontology_mapping,
    validate_tabular_ontology_mapping,
)
from backend.tests.integration.tabular.test_tabular_materialization_provenance_modes import (
    _columns,
    _datatable,
    _mapping,
    _patch_rows,
    _seed_entity_type,
)


def test_validator_rejects_unknown_property_provenance_mode(
    db_session: Session,
    project: Project,
) -> None:
    _seed_entity_type(db_session, project, "account")
    table = _datatable(
        db_session,
        project,
        name="Accounts",
        columns=_columns("account_id", "account_name", "region", "tier"),
        pk_columns=["account_id"],
    )
    mapping_config = _mapping(
        db_session,
        table,
        property_provenance_mode="every_cell",
    ).mapping_config

    with pytest.raises(MappingValidationError, match="property_provenance_mode"):
        validate_tabular_ontology_mapping(
            db_session,
            datatable=table,
            tenant_id=project.tenant_id,
            mapping_config=mapping_config,
        )


def test_row_provenance_mode_still_writes_source_defined_identifier_claims(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_entity_type(db_session, project, "account")
    table = _datatable(
        db_session,
        project,
        name="Accounts",
        columns=_columns("account_id", "account_name", "region", "tier"),
        pk_columns=["account_id"],
        row_count=2,
    )
    mapping = _mapping(
        db_session,
        table,
        property_provenance_mode="row",
        emit_identifier_claims=True,
    )
    _patch_rows(
        monkeypatch,
        {
            table.id: [
                {
                    "account_id": "https://openalex.org/W1",
                    "account_name": "Acme",
                    "region": "NA",
                    "tier": "gold",
                },
                {
                    "account_id": "https://openalex.org/W2",
                    "account_name": "Beta",
                    "region": "EU",
                    "tier": "silver",
                },
            ]
        },
    )

    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()
    claims = list(
        db_session.scalars(
            select(EntityIdentifierClaim)
            .where(col(EntityIdentifierClaim.project_id) == project.id)
            .order_by(col(EntityIdentifierClaim.normalized_value).asc())
        ).all()
    )

    assert run.status == "completed"
    assert len(claims) == 2
    assert [claim.normalized_value for claim in claims] == ["W1", "W2"]
    assert all(claim.metadata_json.get("tabular_contribution_id") for claim in claims)
