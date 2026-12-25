"""Ordinary field writes leave unchanged historical access rows untouched."""

import hashlib
import json
import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operation_input_snapshots import (
    OntologyOperationInputSnapshot,
)
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.tests.integration.access.test_history_data_access_inheritance import _classify
from backend.tests.support.data_access import access_fixture as access_fixture


def test_open_field_insert_preserves_history_rows_but_new_restriction_propagates(
    owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        source = Entity(
            project_id=f.project, tenant_id=f.tenant, entity_type="record", canonical_name="Source"
        )
        operation = OntologyOperationTypeDefinition(
            project_id=f.project,
            tenant_id=f.tenant,
            name="history_" + uuid.uuid4().hex,
            display_name="Capture history",
            target_entity_type="record",
        )
        session.add_all([source, operation])
        session.flush()
        run = OntologyOperationRun(
            project_id=f.project,
            tenant_id=f.tenant,
            operation_type_id=operation.id,
            target_entity_id=source.id,
        )
        session.add(run)
        session.flush()
        encoded = json.dumps({"entities": [{"id": str(source.id)}], "relationships": []})
        snapshot = OntologyOperationInputSnapshot(
            project_id=f.project,
            tenant_id=f.tenant,
            operation_run_id=run.id,
            snapshot=encoded,
            sha256=hashlib.sha256(encoded.encode()).hexdigest(),
        )
        session.add(snapshot)
        session.commit()
        snapshot_id, source_id = snapshot.id, source.id
        run_id, operation_id = run.id, operation.id

    def versions():
        with owner_engine.connect() as connection:
            return tuple(
                connection.execute(
                    text(
                        "SELECT ctid::text FROM ontology_operation_input_snapshots WHERE id=:id "
                        "UNION ALL SELECT ctid::text FROM lodge_private.history_graph_inputs "
                        "WHERE snapshot_id=:id"
                    ),
                    {"id": snapshot_id},
                ).scalars()
            )

    try:
        before = versions()
        with Session(owner_engine) as session:
            field = OntologyPropertyValue(
                project_id=f.project,
                tenant_id=f.tenant,
                entity_id=source_id,
                target_kind="entity",
                property_name="detail",
                raw_text="New detail",
            )
            session.add(field)
            session.commit()
            field_id = field.id
        assert versions() == before

        _classify(owner_engine, f, field_id, restricted=True, table="ontology_property_values")
        assert versions() != before
        with owner_engine.connect() as connection:
            assert connection.scalar(
                text(
                    "SELECT access_tuple_id IS NOT NULL FROM ontology_operation_input_snapshots "
                    "WHERE id=:id"
                ),
                {"id": snapshot_id},
            )
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM ontology_operation_runs WHERE id=:id"), {"id": run_id}
            )
            connection.execute(
                text("DELETE FROM ontology_operation_type_definitions WHERE id=:id"),
                {"id": operation_id},
            )
