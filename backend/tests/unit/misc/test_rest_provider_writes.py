"""HubSpot and Salesloft writes through the durable receipt path and project-scoped auth."""

import uuid

import pytest
from sqlmodel import select

from backend.core.connectors.providers.hubspot.client import HUBSPOT
from backend.core.connectors.providers.hubspot.writeback import HubSpotWriter
from backend.core.connectors.providers.rest_api import writer_token_reader
from backend.core.connectors.providers.salesloft.writeback import SalesloftWriter
from backend.core.connectors.security.crypto import encrypt_credentials
from backend.core.connectors.writers import ConnectorWriteError, WriteContext, write_record
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.writeback_receipts import ConnectorWritebackReceipt
from backend.tests.unit.misc.rest_provider_fakes import ProviderRouter, Route, fixture


def connection(db_session, project, connector_type, status="active"):
    connector = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type=connector_type,
        display_name="CRM",
        credentials_encrypted=encrypt_credentials({"access_token": "saved-token"}),
        status=status,
    )
    db_session.add(connector)
    db_session.commit()
    return connector


def context(session_factory, project, connector, **overrides):
    values = dict(
        session_factory=session_factory,
        connector_id=connector.id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=None,
        background=True,
    )
    values.update(overrides)
    return WriteContext(**values)


def test_token_is_read_with_the_exact_write_action(
    db_session, session_factory, project, monkeypatch
):
    from backend.core.connectors.writers import connection as write_connection_module

    connector = connection(db_session, project, "hubspot")
    actions: list[str] = []
    original = write_connection_module.load_connector_credentials

    def recording(session, current, **kwargs):
        actions.append(kwargs["action"])
        return original(session, current, **kwargs)

    monkeypatch.setattr(write_connection_module, "load_connector_credentials", recording)
    read = writer_token_reader(HUBSPOT, context(session_factory, project, connector))

    assert read("hubspot.Contact.update") == "saved-token"
    assert actions == ["hubspot.Contact.update"]


@pytest.mark.parametrize("boundary", ["project", "tenant", "other_app"])
def test_connection_outside_scope_is_refused_before_any_request(
    db_session, session_factory, project, boundary
):
    connector = connection(
        db_session, project, "salesloft" if boundary == "other_app" else "hubspot"
    )
    overrides = {
        "project": {"project_id": uuid.uuid4()},
        "tenant": {"tenant_id": uuid.uuid4()},
    }.get(boundary, {})
    read = writer_token_reader(HUBSPOT, context(session_factory, project, connector, **overrides))
    with pytest.raises(ConnectorWriteError, match="unavailable in this project"):
        read("hubspot.Contact.create")


def test_paused_connection_releases_no_token(db_session, session_factory, project):
    connector = connection(db_session, project, "hubspot", status="paused")
    read = writer_token_reader(HUBSPOT, context(session_factory, project, connector))
    with pytest.raises(ConnectorWriteError, match="unavailable in this project"):
        read("hubspot.Contact.create")


def test_hubspot_create_replays_from_the_receipt(db_session, session_factory, project, monkeypatch):
    connector = connection(db_session, project, "hubspot")
    router = ProviderRouter(
        [
            Route("GET", "/account-info/v3/details", body=fixture("hubspot", "account_details")),
            Route(
                "POST",
                "/crm/v3/objects/contacts",
                status=201,
                body=fixture("hubspot", "contact_created"),
            ),
            Route("GET", "/account-info/v3/details", body=fixture("hubspot", "account_details")),
        ]
    )
    router.install(monkeypatch)
    write = dict(
        record_type="Contact",
        operation="create",
        record={"email": "taylor@example.com", "firstname": "Taylor"},
        key="athlete-taylor",
    )
    ctx = context(session_factory, project, connector)

    first = write_record(HubSpotWriter(), ctx, **write)
    replay = write_record(HubSpotWriter(), ctx, **write)

    assert first == replay and first["id"] == "104"
    assert len(router.sent("POST", "/crm/v3/objects/contacts")) == 1
    receipt = db_session.exec(
        select(ConnectorWritebackReceipt).where(ConnectorWritebackReceipt.project_id == project.id)
    ).one()
    assert receipt.response["id"] == "104"


def test_salesloft_failure_is_recorded_on_the_receipt(
    db_session, session_factory, project, monkeypatch
):
    connector = connection(db_session, project, "salesloft")
    rejection = fixture("salesloft", "error_validation")
    ProviderRouter(
        [
            Route("GET", "/v2/me", body=fixture("salesloft", "me")),
            Route(
                "POST", "/v2/people", status=422, body=rejection, headers={"x-request-id": "req-9"}
            ),
        ]
    ).install(monkeypatch)

    with pytest.raises(Exception, match="already been taken"):
        write_record(
            SalesloftWriter(),
            context(session_factory, project, connector),
            record_type="Person",
            operation="create",
            record={"email_address": "jordan@example.com"},
            key="athlete-jordan",
        )

    receipt = db_session.exec(
        select(ConnectorWritebackReceipt).where(ConnectorWritebackReceipt.project_id == project.id)
    ).one()
    assert receipt.response is None
    assert receipt.last_failure["status_code"] == 422
    assert receipt.last_failure["request_id"] == "req-9"
    assert receipt.last_failure["response"] == rejection
