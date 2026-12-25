"""Current relationship provenance survives reclaimed scratch without certifying it."""

import uuid

import pytest
from sqlalchemy import text

from backend.modules.ontology.tabular_mapping.materialization.recovery_source_relationships import (
    read_current_relationship_page,
)
from backend.tests.integration.ontology.test_recovery_relationship_evidence import seed

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("damage", [None, "source", "tenant", "provenance", "missing_evidence"])
def test_current_graph_evidence_requires_scope_and_provenance_without_scratch(
    db_session, project, monkeypatch, damage
):
    args, edge, evidence = seed(db_session, project, monkeypatch)
    for name in (
        "tabular_materialization_prepared_rows",
        "tabular_materialization_run_entities",
        "tabular_materialization_run_keys",
    ):
        db_session.execute(
            text(f"DELETE FROM {name} WHERE run_id=:run"),
            {"run": args["plan"]["checkpoint_run_id"]},
        )
    if damage == "source":
        args["plan"]["source_transaction_id"] = str(uuid.uuid4())
    elif damage == "tenant":
        evidence.tenant_id = uuid.uuid4()
    elif damage == "provenance":
        evidence.evidence_locator = {"wrong": True}
    elif damage == "missing_evidence":
        db_session.delete(evidence)
    db_session.commit()
    query = text("SELECT to_jsonb(e),ctid::text FROM entity_relationships e WHERE id=:id")
    before = db_session.execute(query, {"id": edge.id}).one()
    call = {**args, "pins": args["plan"]}
    del call["plan"]
    if damage:
        with pytest.raises(ValueError):
            read_current_relationship_page(db_session, **call)
    else:
        result = read_current_relationship_page(db_session, **call, page_size=1)
        assert len(result.rows) == 1 and result.rows[0]["id"] == str(edge.id)
        assert not result.complete
        terminal = read_current_relationship_page(db_session, **call, after_key=result.next_key)
        assert terminal.complete and not terminal.rows
    assert not db_session.dirty
    db_session.commit()
    assert db_session.execute(query, {"id": edge.id}).one() == before
