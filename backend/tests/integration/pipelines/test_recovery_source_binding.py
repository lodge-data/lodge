"""Source recovery batch bindings cannot borrow another scope or stale output."""

from uuid import uuid4

import pytest

from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.modules.ontology.projection.materialization_semantics import (
    mapping_content_fingerprint,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import (
    _identity_filter_key,
    _row_key,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_source_binding import (
    bind_source_evidence_page,
)
from backend.tests.api.tabular.test_tabular_virtual_property_provenance import fixture

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    "damage",
    [
        None,
        "value",
        "tenant",
        "entity",
        "duplicate",
        "transaction",
        "source",
        "filter",
        "repeat",
        "fingerprint",
    ],
)
def test_current_batch_binding_requires_exact_source_outputs(db_session, project, damage):
    entity, contribution, source, _, mapping, _, _, tx = fixture(db_session, project)
    table = db_session.get(DataTable, mapping.datatable_id)
    table.live_transaction_id = tx.id
    representative = {"playerid": 1, "fullname": "A Player"}
    mapping.mapping_config = {**mapping.mapping_config, "row_filter": {}}
    contribution.row_key = _row_key(table.id, {"playerid": 1})
    contribution.source_columns = representative
    source.identity_filter = {"playerid": 1}
    source.identity_filter_key = _identity_filter_key(source.identity_filter)
    db_session.add_all([table, mapping, contribution, source])
    db_session.commit()
    pins = dict(
        source_transaction_id=str(tx.id),
        mapping_fingerprint=mapping_content_fingerprint(mapping),
        schema_fingerprint=mapping.schema_fingerprint,
    )
    page = [
        dict(identity_values={"playerid": 1}, representative=representative, shadows={"score": 4})
    ]
    db_session.refresh(contribution)
    if damage == "value":
        contribution.source_columns = {**representative, "fullname": "changed"}
    elif damage == "tenant":
        contribution.tenant_id = uuid4()
    elif damage == "entity":
        entity.tenant_id = uuid4()
    elif damage == "duplicate":
        db_session.add(EntityTabularContribution(**{**contribution.model_dump(), "id": uuid4()}))
    elif damage == "transaction":
        contribution.source_transaction_id = None
    elif damage == "source":
        source.entity_id = uuid4()
    elif damage == "filter":
        source.identity_filter = {"playerid": 1, "unexpected": True}
    elif damage == "repeat":
        page *= 2
    elif damage == "fingerprint":
        pins["mapping_fingerprint"] = "changed"
    db_session.add_all([contribution, source, entity])
    if damage == "source":
        # A real missing binding rather than violating the entity FK in fixture setup.
        db_session.delete(source)
    db_session.commit()
    db_session.refresh(contribution)
    before = contribution.model_dump()
    arguments = dict(mapping=mapping, table=table, pins=pins, page=page, check_cancel=lambda: None)
    if damage:
        with pytest.raises(ValueError):
            bind_source_evidence_page(db_session, **arguments)
    else:
        rows = bind_source_evidence_page(db_session, **arguments)
        assert len(rows) == 1
        assert rows[0]["entity_id"] == entity.id
        assert rows[0]["contribution_id"] == contribution.id
        assert rows[0]["source_id"] == source.id
        assert rows[0]["payload"]["fullname"] == "A Player"
    assert not db_session.dirty
    assert contribution.model_dump() == before
