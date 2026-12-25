"""The SaaS Fulfillment API client: the publisher token, the calls and their errors."""

from __future__ import annotations

import httpx
import pytest

from backend.modules.billing.marketplace import client
from backend.modules.metering.presets import GROWTH_PRESET, held_to_allowance

pytestmark = pytest.mark.unit

SUBSCRIPTION = {
    "id": "sub-1",
    "name": "Badger Steel",
    "offerId": "lodge",
    "planId": "starter",
    "saasSubscriptionStatus": "PendingFulfillmentStart",
    "isTest": True,
    "purchaser": {"emailId": "Dana@Plant.example", "objectId": "o1", "tenantId": "t1"},
    "beneficiary": {"emailId": "sam@plant.example", "objectId": "o2", "tenantId": "t1"},
}


class _Microsoft:
    """Stands in for the pooled httpx client, answering as Microsoft's endpoints do."""

    def __init__(self) -> None:
        self.token_requests: list[dict] = []
        self.calls: list[httpx.Request] = []
        self.answers: list[httpx.Response] = []

    def post(self, url, data=None):
        self.token_requests.append({"url": url, **data})
        return httpx.Response(
            200, json={"access_token": f"t{len(self.token_requests)}", "expires_in": 3600}
        )

    def request(self, method, url, params=None, headers=None, json=None):
        self.calls.append(httpx.Request(method, url, params=params, headers=headers, json=json))
        return self.answers.pop(0)


@pytest.fixture
def microsoft(monkeypatch):
    monkeypatch.setattr(client.settings, "microsoft_marketplace_tenant_id", "lodge-tenant")
    monkeypatch.setattr(client.settings, "microsoft_marketplace_client_id", "fulfillment-app")
    monkeypatch.setattr(client.settings, "microsoft_marketplace_client_secret", "secret")
    fake = _Microsoft()
    monkeypatch.setattr(client, "_http", fake)
    client._publisher_token.clear()
    yield fake
    client._publisher_token.clear()


def test_resolve_sends_the_purchase_token_with_the_publisher_token(microsoft):
    microsoft.answers.append(
        httpx.Response(200, json={"id": "sub-1", "subscription": SUBSCRIPTION})
    )

    subscription = client.resolve("ab+cd/ef")

    assert microsoft.token_requests == [
        {
            "url": "https://login.microsoftonline.com/lodge-tenant/oauth2/v2.0/token",
            "grant_type": "client_credentials",
            "client_id": "fulfillment-app",
            "client_secret": "secret",
            "scope": "20e940b3-4c77-4b0b-9a53-9e16a1b010a7/.default",
        }
    ]
    call = microsoft.calls[0]
    assert (call.method, call.url.path) == ("POST", "/api/saas/subscriptions/resolve")
    assert call.url.params["api-version"] == "2018-08-31"
    assert call.headers["x-ms-marketplace-token"] == "ab+cd/ef"
    assert call.headers["authorization"] == "Bearer t1"
    assert (subscription.id, subscription.plan_id, subscription.status) == (
        "sub-1",
        "starter",
        "PendingFulfillmentStart",
    )
    assert subscription.purchaser.email == "dana@plant.example"
    assert subscription.beneficiary.subject == "t1:o2"


def test_the_publisher_token_is_reused_and_renewed_once_on_401(microsoft):
    microsoft.answers += [
        httpx.Response(200, json=SUBSCRIPTION),
        httpx.Response(401),
        httpx.Response(200, json=SUBSCRIPTION),
    ]

    client.get_subscription("sub-1")
    client.get_subscription("sub-1")

    assert len(microsoft.token_requests) == 2
    assert [c.headers["authorization"] for c in microsoft.calls] == [
        "Bearer t1",
        "Bearer t1",
        "Bearer t2",
    ]


def test_an_error_status_raises_with_microsofts_status(microsoft):
    microsoft.answers.append(httpx.Response(404))

    with pytest.raises(client.MarketplaceApiError) as failed:
        client.get_subscription("gone")

    assert failed.value.status == 404


def test_an_incomplete_subscription_is_refused(microsoft):
    microsoft.answers.append(httpx.Response(200, json={"id": "sub-1"}))

    with pytest.raises(client.MarketplaceApiError):
        client.get_subscription("sub-1")


def test_report_operation_patches_the_answer_and_accepts_an_already_settled_operation(microsoft):
    microsoft.answers += [httpx.Response(200), httpx.Response(409)]

    client.report_operation("sub-1", "op-1", succeeded=True)
    client.report_operation("sub-1", "op-1", succeeded=False)

    assert [(c.method, c.url.path) for c in microsoft.calls] == [
        ("PATCH", "/api/saas/subscriptions/sub-1/operations/op-1"),
        ("PATCH", "/api/saas/subscriptions/sub-1/operations/op-1"),
    ]
    assert [c.content for c in microsoft.calls] == [
        b'{"status":"Success"}',
        b'{"status":"Failure"}',
    ]


def test_path_ids_are_escaped(microsoft):
    microsoft.answers.append(httpx.Response(200))

    client.activate("../admin")

    assert microsoft.calls[0].url.raw_path.startswith(
        b"/api/saas/subscriptions/..%2Fadmin/activate"
    )


def test_a_plan_held_to_its_allowance_prices_nothing_and_is_not_free():
    held = held_to_allowance(GROWTH_PRESET)

    assert held.resources.free is False
    assert [a.limit for a in held.resources.allowances] == [
        a.limit for a in GROWTH_PRESET.resources.allowances
    ]
    assert all(a.overage_usd_per_unit is None for a in held.resources.allowances)
    assert all(a.overage_usd_per_unit is not None for a in GROWTH_PRESET.resources.allowances)
