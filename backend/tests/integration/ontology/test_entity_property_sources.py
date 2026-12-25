"""Source names for properties written by row-mode and property-mode mappings."""

from __future__ import annotations

import pytest
from sqlmodel import Session, col, select

from backend.core.ontology.provenance.property_sources import entity_property_sources
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.projects.projects import Project
from backend.modules.ontology.tabular_mapping import materialize_tabular_ontology_mapping
from backend.tests.integration.tabular.test_tabular_materialization_provenance_modes import (
    _columns,
    _datatable,
    _mapping,
    _patch_rows,
    _seed_entity_type,
)


@pytest.mark.usefixtures("acting_admin")
def test_property_sources_cover_row_mode_and_property_mode_tables(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_entity_type(db_session, project, "account")
    columns = _columns("account_id", "account_name", "region", "tier")
    lazy = _datatable(
        db_session, project, name="Accounts tab", columns=columns, pk_columns=["account_id"]
    )
    physical = _datatable(
        db_session, project, name="Tiers tab", columns=columns, pk_columns=["account_id"]
    )
    row = {"account_id": "acct-1", "account_name": "Acme", "region": "NA", "tier": "gold"}
    _patch_rows(monkeypatch, {lazy.id: [row], physical.id: [{**row, "tier": "platinum"}]})
    for table, mode in ((lazy, "row"), (physical, "property")):
        run = materialize_tabular_ontology_mapping(
            db_session,
            mapping=_mapping(db_session, table, property_provenance_mode=mode),
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=project.owner_id,
        )
        db_session.commit()
        assert run.status == "completed"

    # Each mapping wrote its own Acme; read them together, as the entity
    # detail does for a merged component.
    entities = db_session.scalars(
        select(Entity).where(
            col(Entity.project_id) == project.id, col(Entity.canonical_name) == "Acme"
        )
    ).all()
    entity_ids = [entity.id for entity in entities]
    # The row-mode table left no physical rows: only its contributions name it.
    assert (
        db_session.scalars(
            select(OntologyPropertyProvenance.source_id).where(
                col(OntologyPropertyProvenance.entity_id).in_(entity_ids),
                col(OntologyPropertyProvenance.source_id) == lazy.id,
            )
        ).all()
        == []
    )

    result = entity_property_sources(
        db_session,
        entity_ids=entity_ids,
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=None,
    )

    assert result["complete"] is True
    for name in ("region", "tier"):
        assert result["properties"][name] == [
            {"kind": "datatable", "id": str(lazy.id), "name": "Accounts tab"},
            {"kind": "datatable", "id": str(physical.id), "name": "Tiers tab"},
        ]
