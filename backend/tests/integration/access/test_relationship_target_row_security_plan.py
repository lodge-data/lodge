"""Relationship target probes stay primary-key lookups under row security.

``JOIN entities e ON e.id = COALESCE(...)`` cannot be an index condition for
the runtime role: PostgreSQL treats ``COALESCE`` as possibly leaky, so it is
filtered after the row-security quals, against every visible entity. On a
large project that takes seconds per target key, inside a pipeline transaction
holding the project access lock, which freezes table reads and history writes
for the project.
"""

from __future__ import annotations

import json
import uuid

from sqlalchemy import event, text
from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import _row_key
from backend.modules.ontology.tabular_mapping.materialization.target_entities import (
    _load_relationship_target_entities,
)
from backend.tests.support.query_plans import (
    analyze_as_owner,
    plan_nodes,
    seed_filler_entities,
)
from backend.tests.unit.ontology.identity_resolution_source_contract_helpers import source_mapping

_TARGETS = 40
_FILLER = 2_000


def test_target_entities_are_probed_by_primary_key_as_the_runtime_role(
    db_session: Session, project: Project, record_property
) -> None:
    seed_filler_entities(db_session, project.id, project.tenant_id, _FILLER)
    table, mapping = source_mapping(
        db_session, project, entity_type="person", identity_columns=["athlete_key"]
    )
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="test-schema",
        status="completed",
    )
    db_session.add(run)
    people = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name=f"Athlete {i}",
        )
        for i in range(_TARGETS)
    ]
    db_session.add_all(people)
    db_session.flush()
    expected: dict[str, uuid.UUID] = {}
    for i, person in enumerate(people):
        row_key = _row_key(table.id, {"athlete_key": f"athlete-{i}"})
        db_session.add(
            EntityTabularContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=table.id,
                mapping_id=mapping.id,
                materialization_run_id=run.id,
                entity_id=person.id,
                row_key=row_key,
                identity_values={"athlete_key": f"athlete-{i}"},
                updated_at=utcnow(),
            )
        )
        expected[row_key] = person.id
    db_session.commit()
    analyze_as_owner(db_session, "entities", "entity_tabular_contributions")
    assert db_session.scalar(
        text("SELECT relrowsecurity FROM pg_class WHERE oid = 'entities'::regclass")
    ), "the plan only means something with row security enforced"

    calls: list[tuple[str, object]] = []

    def capture(_conn, _cursor, statement, parameters, _context, _many):
        if "requested AS MATERIALIZED" in statement:
            calls.append((statement, parameters))

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", capture)
    try:
        resolved = _load_relationship_target_entities(
            db_session,
            target_mapping=mapping,
            target_row_keys=set(expected),
            tenant_id=project.tenant_id,
            project_id=project.id,
        )
        assert {key: ref.id for key, ref in resolved.items()} == expected
        assert len(calls) == 1
        statement, parameters = calls[0]
        # The key table is ON COMMIT DROP, so explain inside the same transaction.
        with db_session.connection().connection.cursor() as cursor:
            cursor.execute("EXPLAIN (FORMAT JSON) " + statement, parameters)
            plan = cursor.fetchone()[0][0]["Plan"]
    finally:
        event.remove(bind, "before_cursor_execute", capture)
        db_session.rollback()

    entity_scans = [node for node in plan_nodes(plan) if node.get("Relation Name") == "entities"]
    record_property("target_plan", json.dumps(plan))
    assert not [node for node in entity_scans if node["Node Type"] == "Seq Scan"], entity_scans
    # The contributed entity has no other narrowing predicate, so only its
    # primary key keeps the probe off every visible row. The candidate may also
    # be reached through its type index, which is equally bounded.
    probed = {
        node.get("Alias") for node in entity_scans if node.get("Index Name") == "entities_pkey"
    }
    assert "contributed_entity" in probed, entity_scans
