"""Source-derived entity verification preserves values after checkpoint reclamation."""

from dataclasses import replace

import pytest
from sqlalchemy import text

from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.modules.ontology.projection.contract import generated_entity_projection_column_values
from backend.modules.ontology.projection.materialization_semantics import (
    mapping_content_fingerprint,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_source_entities import (
    verify_source_entity_page,
)
from backend.tests.integration.ontology.test_recovery_entity_values import seed_values

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("damage", [None, "name", "shadow", "projection"])
def test_source_entity_values_and_projection_are_read_only(
    db_session, project, monkeypatch, damage
):
    args, entity = seed_values(db_session, project, monkeypatch)
    mapping, table = args["mapping"], args["table"]
    binding = args["page"].rows[0]
    contribution = db_session.get(EntityTabularContribution, binding["contribution_id"])
    mapping.mapping_config = {
        **mapping.mapping_config,
        "name_column": None,
        "property_mappings": [],
        "row_filter": {},
        "entity_type": "person",
    }
    validation = replace(
        args["validation"], time_series_properties=mapping.mapping_config["time_series_properties"]
    )
    projection = generated_entity_projection_column_values(
        args["projection_envelope"], properties=["_tabular", "canonical_name"]
    )
    for key, value in projection.items():
        if key not in {"projection_run_id", "source_materialization_id"}:
            setattr(contribution, key, value)
    page = [
        dict(
            identity_values=contribution.identity_values,
            representative=contribution.source_columns,
            shadows={"score": 3},
        )
    ]
    if damage == "name":
        entity.canonical_name = "Wrong"
    elif damage == "shadow":
        entity.properties = {**entity.properties, "score": 999}
    elif damage == "projection":
        contribution.output_locator = {"properties": ["wrong"]}
    for name in ("tabular_materialization_prepared_rows", "tabular_materialization_run_entities"):
        db_session.execute(
            text(f"DELETE FROM {name} WHERE run_id=:run"), {"run": binding["run_id"]}
        )
    db_session.add_all([mapping, entity, contribution])
    db_session.commit()
    pins = dict(
        source_transaction_id=str(table.live_transaction_id),
        schema_fingerprint=mapping.schema_fingerprint,
        mapping_fingerprint=mapping_content_fingerprint(mapping),
    )
    query = text("SELECT to_jsonb(e),ctid::text FROM entities e WHERE id=:id")
    before = db_session.execute(query, {"id": entity.id}).one()
    kwargs = dict(
        mapping=mapping,
        table=table,
        pins=pins,
        page=page,
        validation=validation,
        projection_envelope=args["projection_envelope"],
        check_cancel=lambda: None,
    )
    if damage:
        with pytest.raises(ValueError, match="values differ|projection differs"):
            verify_source_entity_page(db_session, **kwargs)
    else:
        rows, claims = verify_source_entity_page(db_session, **kwargs)
        assert len(rows) == 1 and rows[0]["entity_id"] == entity.id
        assert not claims
    assert not db_session.dirty
    db_session.commit()
    assert db_session.execute(query, {"id": entity.id}).one() == before
