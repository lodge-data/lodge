"""Lodge-funded SMS is set up by system admins only and never returns the auth token."""

from sqlmodel import select

from backend.models.tenants.tenant_config_overrides import TenantConfigOverride
from backend.models.tenants.tenants import Tenant

SUBACCOUNT = {
    "account_sid": "AC" + "a" * 32,
    "auth_token": "secret-twilio-token-0000",
    "messaging_service_sid": "MG" + "b" * 32,
}


def test_sms_funding_setup(admin_client, db_session):
    tenant = Tenant(name="SMS setup", slug="sms-setup", settings_json={"max_projects": 3})
    db_session.add(tenant)
    db_session.commit()
    url = f"/api/admin/tenants/{tenant.id}/sms-funding"
    policy = {"included_monthly_usd": 25, "after_allowance": "bill"}

    refused = admin_client.put(url, json={"policy": policy})
    assert refused.status_code == 422
    assert "subaccount" in refused.json()["detail"]

    response = admin_client.put(url, json={"policy": policy, "credential": SUBACCOUNT})
    assert response.status_code == 200, response.text
    assert "secret-twilio-token" not in response.text
    view = admin_client.get(url).json()
    assert view["policy"]["included_monthly_usd"] == 25
    assert view["credential"] == {
        "account_sid": SUBACCOUNT["account_sid"],
        "messaging_service_sid": SUBACCOUNT["messaging_service_sid"],
    }
    assert view["usage"]["next_payer"] == "lodge"
    db_session.refresh(tenant)
    assert tenant.settings_json["max_projects"] == 3
    row = db_session.exec(
        select(TenantConfigOverride).where(TenantConfigOverride.tenant_id == tenant.id)
    ).one()
    assert "secret-twilio-token" not in str(row.value)
    # The generic tenant config route cannot overwrite the funding credential.
    assert (
        admin_client.put(
            f"/api/admin/tenants/{tenant.id}/config/{row.key}", json={"value": "x"}
        ).status_code
        == 400
    )
    # An invalid credential change rolls back and keeps the policy as it was.
    bad = admin_client.put(
        url,
        json={
            "policy": {"included_monthly_usd": 99},
            "credential": {"account_sid": "nope", "auth_token": "y" * 20},
        },
    )
    assert bad.status_code == 422
    assert admin_client.get(url).json()["policy"]["included_monthly_usd"] == 25

    off = admin_client.put(url, json={"policy": None})
    assert off.status_code == 200 and off.json()["policy"] is None


def test_sms_funding_is_system_admin_only(user_client, db_session):
    tenant = Tenant(name="SMS denied", slug="sms-denied")
    db_session.add(tenant)
    db_session.commit()
    url = f"/api/admin/tenants/{tenant.id}/sms-funding"
    assert user_client.get(url).status_code in (401, 403)
    assert user_client.put(url, json={"policy": None}).status_code in (401, 403)


def _twilio_connection(db_session, project, connector_type="twilio"):
    from backend.core.connectors.security.crypto import encrypt_credentials
    from backend.models.connectors.configs import ConnectorConfig

    own = connector_type == "twilio"
    row = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type=connector_type,
        display_name="Texts",
        credentials_encrypted=encrypt_credentials(
            {"account_sid": SUBACCOUNT["account_sid"], "auth_token": "t" * 32} if own else {}
        ),
        config_json={"sender": SUBACCOUNT["messaging_service_sid"]} if own else {},
        status="active",
    )
    db_session.add(row)
    db_session.commit()
    return row


def test_finish_setup_points_replies_at_lodge(admin_client, db_session, project, monkeypatch):
    from backend.core.connectors.providers.twilio import client as twilio_client

    monkeypatch.setattr("backend.core.wopi.origin.public_origin", lambda: "https://lodge.example")
    row = _twilio_connection(db_session, project)
    service = {"inbound_request_url": None}
    monkeypatch.setattr(
        twilio_client.TwilioClient, "messaging_service", lambda self, sid: dict(service)
    )

    def set_url(self, sid, url):
        service["inbound_request_url"] = url
        return {}

    monkeypatch.setattr(twilio_client.TwilioClient, "set_service_inbound_url", set_url)
    url = f"/api/connectors/{row.id}/setup"
    [item] = admin_client.get(url).json()["items"]
    expected = f"https://lodge.example/api/connectors/{row.id}/twilio/inbound"
    assert (item["status"], item["value"], item["can_apply"]) == ("todo", expected, True)
    assert "Messaging" in item["instructions"]
    [item] = admin_client.post(url, json={"key": item["key"]}).json()["items"]
    assert item["status"] == "done" and service["inbound_request_url"] == expected
    assert admin_client.post(url, json={"key": "nope"}).status_code == 422


def test_finish_setup_explains_a_non_public_lodge(admin_client, db_session, project, monkeypatch):
    monkeypatch.setattr("backend.core.wopi.origin.public_origin", lambda: "http://localhost:8000")
    row = _twilio_connection(db_session, project)
    [item] = admin_client.get(f"/api/connectors/{row.id}/setup").json()["items"]
    assert item["status"] == "unavailable" and not item["can_apply"]


def test_lodge_texting_eligibility_and_creation(admin_client, db_session, project):
    url = f"/api/connectors/types/lodge_sms/eligibility?project_id={project.id}"
    refused = admin_client.get(url).json()
    assert refused["eligible"] is False and "not turned on" in refused["reason"]
    body = {
        "project_id": str(project.id),
        "connector_type": "lodge_sms",
        "display_name": "Team texts",
        "config": {},
        "credentials": {},
    }
    created = admin_client.post("/api/connectors", json=body)
    assert created.status_code == 400 and "not turned on" in created.json()["detail"]

    funded = admin_client.put(
        f"/api/admin/tenants/{project.tenant_id}/sms-funding",
        json={"policy": {"included_monthly_usd": 5}, "credential": SUBACCOUNT},
    )
    assert funded.status_code == 200, funded.text
    assert admin_client.get(url).json() == {"eligible": True, "reason": None}
    assert admin_client.post("/api/connectors", json=body).status_code == 200
    twilio = admin_client.get(f"/api/connectors/types/twilio/eligibility?project_id={project.id}")
    assert twilio.json()["eligible"] is True
