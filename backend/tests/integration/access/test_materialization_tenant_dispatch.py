"""A durable materialization keeps its owner across system/admin dispatch."""

import uuid
from contextlib import nullcontext
from types import SimpleNamespace

import pandas as pd
import pytest
from sqlmodel import Session, select

from backend.config import settings
from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.core.ops import drain_lease
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection.async_runs import enqueue_materialization_run
from backend.modules.ontology.projection.materialization_run_kind import (
    dispatch_materialization_run,
)
from backend.modules.ontology.tabular_mapping import schema_fingerprint
from backend.tests.support.acting_person import acting_as
from backend.tests.support.entity_encoder_access import system_actor
from backend.workers import TenantContextMiddleware
from backend.workers.tabular_materialization import (
    enqueue_tabular_materialization_run,
    run_tabular_materialization_actor,
)

pytestmark = pytest.mark.integration

_ACTOR = run_tabular_materialization_actor.actor_name


@pytest.fixture
def durable_source(engine, owner_engine):
    from sqlalchemy import delete

    from backend.models.access.users import User
    from backend.models.assets.edges import AssetEdge
    from backend.models.projects.projects import Project
    from backend.tests.conftest import DEFAULT_TEST_TENANT_ID, _create_user

    with Session(engine) as session:
        owner = _create_user(
            session, email=f"dispatch-{uuid.uuid4().hex}@test.local", is_admin=True
        )
        project = Project(tenant_id=DEFAULT_TEST_TENANT_ID, owner_id=owner.id, name="Queued source")
        session.add(project)
        session.commit()
        project_id, owner_id = project.id, owner.id
        from backend.core.middleware.principal_context import AccessPrincipal, principal_scope

        with (
            tenant_scope(project.tenant_id),
            principal_scope(AccessPrincipal("user", str(owner_id))),
        ):
            try:
                yield session, project, SimpleNamespace(engine=engine, owner_engine=owner_engine)
            finally:
                session.rollback()
                with Session(owner_engine) as owner_session:
                    owner_session.execute(
                        delete(DomainEvent).where(DomainEvent.actor_id == owner_id)
                    )
                    owner_session.execute(delete(AssetEdge).where(AssetEdge.created_by == owner_id))
                    owner_session.commit()
                session.execute(delete(Project).where(Project.id == project_id))
                session.execute(delete(User).where(User.id == owner_id))
                session.commit()


@pytest.mark.parametrize("ambient_tenant", [None, "owner", "other"])
@pytest.mark.parametrize("producer", ["recovery", "scheduled"])
def test_worker_projects_native_source_under_persisted_owner(
    durable_source, monkeypatch, ambient_tenant, producer
):
    db_session, project, connections = durable_source
    monkeypatch.setattr(settings, "iceberg_enabled", False)
    monkeypatch.setattr(settings, "new_table_storage_format", "native")
    table = create_table_from_dataframe(
        session=db_session,
        project_id=project.id,
        display_name="Orders",
        df=pd.DataFrame([{"order_number": "PO-101", "quantity": 25}]),
        source_filename="orders.csv",
    )
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="sales_order",
            display_name="Sales order",
            properties=[],
        )
    )
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Order mapping",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config={
            "entity_type": "sales_order",
            "identity_columns": ["order_number"],
            "name_column": "order_number",
            "aggregation": "row_per_entity",
            "property_mappings": [{"property": "quantity", "column": "quantity", "type": "number"}],
            "relationship_mappings": [],
            "schema_fingerprint": schema_fingerprint(table),
        },
    )
    db_session.add(mapping)
    db_session.commit()
    run = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    run_id = run.id
    db_session.commit()

    monkeypatch.setattr("backend.workers.runtime.refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(drain_lease, "hold_drain_lease", lambda *a, **k: nullcontext())
    monkeypatch.setattr(
        "backend.workers.asset_graph.enqueue_asset_graph_drain", lambda *a, **k: None
    )
    messages = []
    middleware = TenantContextMiddleware()

    def enqueue(**options):
        message = run_tabular_materialization_actor.message_with_options(**options)
        middleware.before_enqueue(None, message, None)
        messages.append(message)

    monkeypatch.setattr(run_tabular_materialization_actor, "send_with_options", enqueue)
    caller_tenant = (
        project.tenant_id if ambient_tenant == "owner" else uuid.uuid4() if ambient_tenant else None
    )
    # Dispatch and execution are reviewed system work; neither carries the person who queued it.
    with system_actor(monkeypatch, connections, _ACTOR), tenant_scope(caller_tenant):
        if producer == "scheduled":
            enqueue_tabular_materialization_run(str(run_id))
        else:
            dispatch_materialization_run(run_id=run_id)
        assert get_tenant_id() == caller_tenant
    if ambient_tenant == "other":
        assert messages == []
        return
    assert len(messages) == 1
    message = messages[0]
    assert message.options["tenant_id"] == str(project.tenant_id)
    middleware.before_process_message(None, message)
    try:
        with system_actor(monkeypatch, connections, _ACTOR):
            run_tabular_materialization_actor.fn(*message.args, **message.kwargs)
    finally:
        middleware.after_process_message(None, message)
    assert get_tenant_id() is None
    db_session.expire_all()
    finished = db_session.get(TabularOntologyMaterializationRun, run_id)
    assert finished.status == "completed", finished.error
    assert finished.attempt_count == 1
    assert finished.row_count == 1 and finished.entity_count == 1
    with acting_as(project.owner_id, project.tenant_id):
        db_session.commit()
        entity = db_session.exec(select(Entity).where(Entity.project_id == project.id)).one()
        assert entity.canonical_name == "PO-101"
        assert entity.properties["quantity"] == 25
        assert entity.properties["_tabular"]["datatable_id"] == str(table.id)
