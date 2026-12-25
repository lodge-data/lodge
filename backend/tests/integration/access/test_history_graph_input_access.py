"""Exact operation graph inputs retain each included record's requirements."""

import hashlib
import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_operation_input_snapshots import (
    OntologyOperationInputSnapshot,
)
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.models.projects.projects import Project
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.integration.access.test_history_access_concurrency import _wait_for_lock
from backend.tests.integration.access.test_history_data_access_inheritance import _classify, _grant
from backend.tests.support.data_access import access_fixture as access_fixture


@pytest.mark.parametrize("reference", ["missing", "foreign_project"])
def test_graph_snapshot_rejects_unknown_or_foreign_inputs(owner_engine, access_fixture, reference):
    f = access_fixture
    foreign_project = None
    with Session(owner_engine) as session:
        target = Entity(
            project_id=f.project, tenant_id=f.tenant, entity_type="record", canonical_name="Target"
        )
        operation = OntologyOperationTypeDefinition(
            project_id=f.project,
            tenant_id=f.tenant,
            name="graph_" + uuid.uuid4().hex,
            display_name="Graph operation",
            target_entity_type="record",
        )
        session.add_all([target, operation])
        session.flush()
        run = OntologyOperationRun(
            project_id=f.project,
            tenant_id=f.tenant,
            operation_type_id=operation.id,
            target_entity_id=target.id,
        )
        session.add(run)
        source_id = uuid.uuid4()
        if reference == "foreign_project":
            project = Project(
                name="Other input", owner_id=uuid.UUID(f.principal.principal_id), tenant_id=f.tenant
            )
            session.add(project)
            session.flush()
            foreign_project = project.id
            session.add(
                Entity(
                    id=source_id,
                    project_id=project.id,
                    tenant_id=f.tenant,
                    entity_type="record",
                    canonical_name="Other source",
                )
            )
        session.commit()
        run_id, operation_id = run.id, operation.id
    encoded = json.dumps({"entities": [{"id": str(source_id)}], "relationships": []})
    try:
        with Session(owner_engine) as session:
            session.add(
                OntologyOperationInputSnapshot(
                    project_id=f.project,
                    tenant_id=f.tenant,
                    operation_run_id=run_id,
                    snapshot=encoded,
                    sha256=hashlib.sha256(encoded.encode()).hexdigest(),
                )
            )
            with pytest.raises(DBAPIError) as error:
                session.flush()
            assert error.value.orig.pgcode == "23514"
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM ontology_operation_runs WHERE id=:id"), {"id": run_id}
            )
            connection.execute(
                text("DELETE FROM ontology_operation_type_definitions WHERE id=:id"),
                {"id": operation_id},
            )
            if foreign_project:
                connection.execute(
                    text("DELETE FROM projects WHERE id=:id"), {"id": foreign_project}
                )


@pytest.mark.parametrize("capture_order", ["before", "after", "concurrent"])
@pytest.mark.parametrize("restriction", ["entity", "relationship", "property"])
def test_exact_graph_snapshot_requires_all_included_records(
    engine, owner_engine, access_fixture, capture_order, restriction
):
    f = access_fixture
    with Session(owner_engine) as session:
        source = Entity(
            project_id=f.project, tenant_id=f.tenant, entity_type="record", canonical_name="Input"
        )
        operation = OntologyOperationTypeDefinition(
            project_id=f.project,
            tenant_id=f.tenant,
            name="graph_" + uuid.uuid4().hex,
            display_name="Graph operation",
            target_entity_type="record",
        )
        session.add_all([source, operation])
        session.flush()
        neighbor = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="record",
            canonical_name="Neighbor",
        )
        session.add(neighbor)
        session.flush()
        relationship = EntityRelationship(
            project_id=f.project,
            tenant_id=f.tenant,
            from_entity_id=source.id,
            to_entity_id=neighbor.id,
            relationship_type="related_to",
        )
        property_value = OntologyPropertyValue(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_id=source.id,
            target_kind="entity",
            property_name="detail",
            raw_text="Private value",
        )
        session.add_all([relationship, property_value])
        session.flush()
        labeled_id, labeled_table = {
            "entity": (source.id, "entities"),
            "relationship": (relationship.id, "entity_relationships"),
            "property": (property_value.id, "ontology_property_values"),
        }[restriction]
        relationship_id = relationship.id
        requirement = intern_requirements(
            session,
            f.project,
            AccessRequirements(frozenset({ScopeRequirement(f.dimension, frozenset({f.first}))})),
        )
        run = OntologyOperationRun(
            project_id=f.project,
            tenant_id=f.tenant,
            operation_type_id=operation.id,
            target_entity_id=source.id,
        )
        session.add(run)
        session.commit()
        source_id, run_id, operation_id = source.id, run.id, operation.id
    encoded = (
        json.dumps(
            {
                "schema_version": 1,
                "root_entity_id": str(source_id),
                "entities": [
                    {"id": str(source_id), "properties": {"detail": "Full private value ☃"}}
                ],
                "relationships": [
                    {"id": str(relationship_id), "properties": {"detail": "Private value"}}
                ],
            },
            indent=2,
        )
        + "\n"
    )
    try:

        def classify():
            _classify(owner_engine, f, labeled_id, restricted=True, table=labeled_table)

        if capture_order == "after":
            classify()
        with Session(owner_engine) as session:
            snapshot = OntologyOperationInputSnapshot(
                project_id=f.project,
                tenant_id=f.tenant,
                operation_run_id=run_id,
                snapshot=encoded,
                sha256=hashlib.sha256(encoded.encode()).hexdigest(),
            )
            session.add(snapshot)
            session.flush()
            if capture_order == "concurrent":
                started, pids = Event(), []

                def concurrent_classify():
                    with Session(owner_engine) as other:
                        other.execute(text("SET LOCAL lock_timeout='8s'"))
                        pids.append(other.scalar(text("SELECT pg_backend_pid()")))
                        started.set()
                        other.execute(
                            text(
                                f"UPDATE {labeled_table} SET own_access_tuple_id=:tuple "
                                "WHERE id=:id"
                            ),
                            {"tuple": requirement, "id": labeled_id},
                        )
                        other.commit()

                with ThreadPoolExecutor(max_workers=1) as executor:
                    future = executor.submit(concurrent_classify)
                    try:
                        assert started.wait(10)
                        _wait_for_lock(owner_engine, pids[0])
                    finally:
                        session.commit()
                    future.result(timeout=15)
            else:
                session.commit()
            snapshot_id = snapshot.id

        def read():
            with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
                return session.scalar(
                    text("SELECT snapshot FROM ontology_operation_input_snapshots WHERE id=:id"),
                    {"id": snapshot_id},
                )

        if capture_order == "before":
            classify()
        assert read() is None
        grant = uuid.uuid4()
        _grant(owner_engine, f, grant, allowed=True)
        assert read() == encoded
        _classify(owner_engine, f, labeled_id, restricted=False, table=labeled_table)
        _grant(owner_engine, f, grant, allowed=False)
        assert read() is None
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM ontology_operation_runs WHERE id=:id"), {"id": run_id}
            )
            connection.execute(
                text("DELETE FROM ontology_operation_type_definitions WHERE id=:id"),
                {"id": operation_id},
            )
