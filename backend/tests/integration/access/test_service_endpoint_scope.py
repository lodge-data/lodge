"""Token- and signature-authenticated callers have no signed-in person.

Row security shows such a request no connector or trigger. The service scope
runs it as the owner accountable for the endpoint, and as nobody when there is
no such endpoint.
"""

import uuid

import pytest
from sqlmodel import Session, select

from backend.core.connectors.security.crypto import encrypt_credentials
from backend.core.db.service_endpoints import service_endpoint_scope
from backend.core.middleware.principal_context import get_access_principal, principal_scope
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines import ManagedPipelineDefinition, ManagedPipelineTrigger
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration


@pytest.fixture
def endpoints(owner_engine, access_fixture):
    f = access_fixture
    owner = uuid.UUID(f.principal.principal_id)
    with Session(owner_engine, expire_on_commit=False) as session:
        connector = ConnectorConfig(
            project_id=f.project,
            tenant_id=f.tenant,
            connector_type="paperless_parts",
            display_name="Quotes",
            config_json={},
            credentials_encrypted=encrypt_credentials({"api_token": "test"}),
        )
        definition = ManagedPipelineDefinition(
            project_id=f.project, tenant_id=f.tenant, owner_id=owner, name="Quote events"
        )
        session.add(connector)
        session.add(definition)
        session.flush()
        trigger = ManagedPipelineTrigger(
            project_id=f.project,
            tenant_id=f.tenant,
            definition_id=definition.id,
            trigger_key="events",
            trigger_type="webhook",
            display_name="Events",
        )
        session.add(trigger)
        session.commit()
    try:
        yield f, connector, trigger
    finally:
        with Session(owner_engine) as session:
            for row in (trigger, definition, connector):
                stored = session.get(type(row), row.id)
                if stored is not None:
                    session.delete(stored)
                    session.flush()
            session.commit()


@pytest.mark.parametrize("kind", ["connector", "trigger"])
def test_an_endpoint_is_readable_only_as_its_owner(engine, endpoints, kind):
    f, connector, trigger = endpoints
    row = connector if kind == "connector" else trigger
    lookup = select(type(row)).where(type(row).id == row.id)
    with principal_scope(None), Session(engine) as session:
        assert session.exec(lookup).first() is None
        with service_endpoint_scope(session, kind, row.id):
            principal = get_access_principal()
            assert principal is not None and principal.kind == "user"
            assert principal.principal_id == f.principal.principal_id
            assert get_tenant_id() == f.tenant
            assert session.exec(lookup).one().id == row.id
        assert get_access_principal() is None


def test_an_unknown_endpoint_gives_no_access(engine, endpoints):
    _f, connector, trigger = endpoints
    with principal_scope(None), Session(engine) as session:
        for kind, identifier in (
            ("connector", uuid.uuid4()),
            ("connector", trigger.id),
            ("trigger", connector.id),
        ):
            with service_endpoint_scope(session, kind, identifier):
                assert get_access_principal() is None
                assert session.get(ConnectorConfig, connector.id) is None
