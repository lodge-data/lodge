"""Current graph fences detect intervening writes to every provenance witness."""

import pytest
from sqlalchemy import text

from backend.modules.ontology.tabular_mapping.materialization import recovery_source_graph_revision
from backend.modules.ontology.tabular_mapping.materialization.recovery_source_relationships import (
    read_current_relationship_page,
)
from backend.tests.integration.ontology.test_recovery_relationship_evidence import seed

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    "changed",
    [
        None,
        "entity_relationships",
        "ontology_relationship_contributions",
        "entity_tabular_contributions",
        "entities",
        "tabular_ontology_mappings",
    ],
)
def test_source_graph_witnesses_are_fenced_even_when_timestamps_stay_the_same(
    db_session, project, monkeypatch, changed
):
    args, edge, evidence = seed(db_session, project, monkeypatch)
    call = {**args, "pins": args["plan"]}
    del call["plan"]
    page = read_current_relationship_page(db_session, **call)
    revision_args = dict(
        mapping=args["mapping"],
        rows=page.rows,
        resolved=args["resolved"],
        check_cancel=lambda: None,
    )
    before = recovery_source_graph_revision.source_graph_revision(db_session, **revision_args)
    keys = {
        "entity_relationships": edge.id,
        "ontology_relationship_contributions": evidence.id,
        "entity_tabular_contributions": page.rows[0]["source"]["id"],
        "entities": page.rows[0]["source"]["entity_id"],
        "tabular_ontology_mappings": args["mapping"].id,
    }
    db_session.commit()
    if changed:
        db_session.execute(
            text(f"UPDATE {changed} SET updated_at=updated_at WHERE id=:id"), {"id": keys[changed]}
        )
    db_session.commit()
    after = recovery_source_graph_revision.source_graph_revision(db_session, **revision_args)
    assert (before == after) == (changed is None)
    assert not db_session.dirty
