"""Legacy relationship provenance is checked without rewriting graph records."""

import uuid
from copy import deepcopy

import pytest
from sqlalchemy import text
from sqlmodel import select

from backend.core.ontology.provenance.properties import datatable_cell_source_locator
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.tables.tabular_materialization_scratch import TabularMaterializationRunKey
from backend.modules.ontology.projection.contract import AssetSelection, ProjectionEnvelope
from backend.modules.ontology.projection.materialization_dependencies import (
    relationship_dependency_fingerprint,
)
from backend.modules.ontology.projection.materialization_semantics import (
    mapping_content_fingerprint,
)
from backend.modules.ontology.relationship_contributions.tabular_assertions import (
    tabular_assertion_id,
)
from backend.modules.ontology.tabular_mapping.common import _ResolvedRelationshipMapping
from backend.modules.ontology.tabular_mapping.materialization.recovery_relationships import (
    verify_retained_relationship_page,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_match_window import (
    relationship_contribution_key,
)
from backend.tests.integration.pipelines.test_recovery_checkpoint import prepared

pytestmark = pytest.mark.integration


def seed(session, project, monkeypatch):
    base, contribution, _, ledger = prepared(session, project, monkeypatch)
    mapping, table = base["mapping"], base["table"]
    rel = {
        "relationship_type": "observed_with",
        "source_columns": ["playerid"],
        "target_identity_columns": ["playerid"],
        "target_datatable_id": str(table.id),
        "target_entity_type": "person",
        "source_value_format": "scalar",
    }
    mapping.mapping_config = {
        **mapping.mapping_config,
        "entity_type": "person",
        "identity_columns": ["playerid"],
        "relationship_mappings": [rel],
    }
    session.add(mapping)
    entity = session.get(Entity, contribution.entity_id)
    entity.entity_type = "person"
    session.add(entity)
    envelope = ProjectionEnvelope(
        run_id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        source=AssetSelection(asset_kind="datatable", asset_id=table.id),
        projector_id=f"tabular_relationship_join:{mapping.id}",
        write_scope=f"tabular_relationship_join:{mapping.id}",
    )
    key = relationship_contribution_key(
        relationship=rel,
        mapping_id=mapping.id,
        row_key=contribution.row_key,
        from_entity_id=entity.id,
        to_entity_id=entity.id,
    )
    properties = {
        "_tabular": {
            "mapping_id": str(mapping.id),
            "datatable_id": str(table.id),
            "row_key": contribution.row_key,
            "relationship_key": key,
            "projector_key": "tabular_relationship_join",
        }
    }
    fields = dict(
        project_id=project.id,
        tenant_id=project.tenant_id,
        from_entity_id=entity.id,
        to_entity_id=entity.id,
        relationship_type=rel["relationship_type"],
        source_asset_kind="datatable",
        source_asset_id=table.id,
        projector_id=envelope.projector_id,
        write_scope=envelope.write_scope,
        review_status="accepted",
        confidence=None,
    )
    edge = EntityRelationship(**fields, properties=properties)
    session.add(edge)
    session.flush()
    evidence = OntologyRelationshipContribution(
        **fields,
        contribution_key=key,
        relationship_id=edge.id,
        relationship_properties=properties,
        status="active",
        polarity="asserted",
        evidence_locator=datatable_cell_source_locator(
            row_key=contribution.row_key,
            identity=contribution.identity_values,
            columns=rel["source_columns"],
            source_transaction_id=table.live_transaction_id,
        ),
    )
    session.add(evidence)
    for kind, value in [
        ("relationship_id", str(edge.id)),
        ("relationship_key", key),
        ("assertion_id", str(tabular_assertion_id(key))),
    ]:
        session.add(
            TabularMaterializationRunKey(
                run_id=ledger.run_id,
                generation=ledger.generation,
                kind=kind,
                key=value,
                is_new=False,
            )
        )
    session.commit()
    plan = {
        **base["plan"],
        "mapping_fingerprint": mapping_content_fingerprint(mapping),
        "relationship_dependencies": relationship_dependency_fingerprint(session, mapping=mapping),
    }
    return (
        dict(
            mapping=mapping,
            table=table,
            plan=plan,
            resolved=[
                _ResolvedRelationshipMapping(
                    rel, mapping, {}, target_identity_types={"playerid": "INTEGER"}
                )
            ],
            projection_envelope=envelope,
            check_cancel=lambda: None,
        ),
        edge,
        evidence,
    )


@pytest.mark.parametrize("legacy_null_tenant", [False, True])
def test_retained_legacy_evidence_is_verified_without_graph_writes(
    db_session, project, monkeypatch, legacy_null_tenant
):
    if legacy_null_tenant:
        project.tenant_id = None
        db_session.add(project)
        db_session.commit()
    args, edge, evidence = seed(db_session, project, monkeypatch)
    q = text("SELECT to_jsonb(e),ctid::text FROM entity_relationships e WHERE id=:id")
    before = db_session.execute(q, {"id": edge.id}).one()
    result = verify_retained_relationship_page(db_session, **args)
    assert result.complete and len(result.rows) == 1
    assert result.rows[0]["evidence_id"] == str(evidence.id)
    assert db_session.execute(q, {"id": edge.id}).one() == before


@pytest.mark.parametrize(
    "damage",
    [
        "key",
        "locator",
        "properties",
        "polarity",
        "projection",
        "missing_evidence",
        "duplicate_evidence",
        "missing_key",
        "missing_relationship_key",
        "endpoint_type",
    ],
)
def test_unproven_relationship_evidence_is_refused(db_session, project, monkeypatch, damage):
    args, edge, evidence = seed(db_session, project, monkeypatch)
    db_session.refresh(evidence)
    if damage == "key":
        evidence.contribution_key = "incorrect"
    elif damage == "locator":
        evidence.evidence_locator = {}
    elif damage == "properties":
        edge.properties = {"_tabular": {"mapping_id": str(args["mapping"].id)}}
        db_session.add(edge)
    elif damage == "polarity":
        evidence.polarity = "denied"
    elif damage == "projection":
        edge.write_scope = "another-scope"
        db_session.add(edge)
    elif damage == "missing_evidence":
        evidence.status = "revoked"
    elif damage == "duplicate_evidence":
        db_session.add(
            OntologyRelationshipContribution(
                **{
                    **evidence.model_dump(),
                    "id": uuid.uuid4(),
                    "contribution_key": "extra-key",
                }
            )
        )
    elif damage in {"missing_key", "missing_relationship_key"}:
        key = db_session.exec(
            select(TabularMaterializationRunKey).where(
                TabularMaterializationRunKey.run_id == args["plan"]["checkpoint_run_id"],
                TabularMaterializationRunKey.kind
                == ("assertion_id" if damage == "missing_key" else "relationship_key"),
            )
        ).one()
        db_session.delete(key)
    elif damage == "endpoint_type":
        entity = db_session.get(Entity, edge.to_entity_id)
        entity.entity_type = "organization"
        db_session.add(entity)
    db_session.add(evidence)
    db_session.commit()
    db_session.refresh(evidence)
    before = deepcopy(evidence.model_dump())
    with pytest.raises(ValueError):
        verify_retained_relationship_page(db_session, **args)
    assert evidence.model_dump() == before and not db_session.dirty


@pytest.mark.parametrize("wrong_tenant", ["other", "null"])
def test_relationship_evidence_cannot_cross_tenant_scope(
    db_session, project, monkeypatch, provisioned_tenant, wrong_tenant
):
    args, _, evidence = seed(db_session, project, monkeypatch)
    evidence.tenant_id = provisioned_tenant.id if wrong_tenant == "other" else None
    db_session.add(evidence)
    db_session.commit()
    with pytest.raises(ValueError, match="one retained legacy evidence record"):
        verify_retained_relationship_page(db_session, **args)
