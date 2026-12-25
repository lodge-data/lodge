"""Unit tests for the Meta Ads connector source, client, and writebacks."""

from __future__ import annotations

import json
import uuid
from typing import Any

import httpx
import pytest

from backend.core.connectors.providers.meta_ads.client import (
    GRAPH_API_VERSION,
    META_ADS,
    MetaAdsClient,
    normalize_ad_account_id,
)
from backend.core.connectors.providers.meta_ads.writeback import MetaAdsWriter
from backend.core.connectors.sources.meta_ads import MetaAdsSource
from backend.core.connectors.writers import ConnectorWriteError, WriteContext
from backend.core.connectors.writers.connection import WriteConnection

pytestmark = pytest.mark.unit


def _mock_http(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def _write_context() -> WriteContext:
    return WriteContext(
        connector_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        actor_id=uuid.uuid4(),
        background=False,
        session_factory=lambda: None,  # type: ignore[return-value]
    )


def test_ad_account_id_normalization_and_injection_rejection() -> None:
    assert normalize_ad_account_id("123456789") == "act_123456789"
    assert normalize_ad_account_id("act_987654321") == "act_987654321"
    for bad in ("", "act_123/campaigns", "../etc", "act_abc", True):
        with pytest.raises(ValueError):
            normalize_ad_account_id(bad)


def test_meta_ads_spec_and_check_connection() -> None:
    spec = MetaAdsSource.spec()
    assert spec.connector_type == "meta_ads"
    assert spec.supports_oauth is False
    assert "ad_account_id" in spec.config_schema["required"]
    assert "access_token" in spec.credentials_schema["required"]

    source = MetaAdsSource(
        {"access_token": "tok-123"},
        {"ad_account_id": "12345", "objects": ["campaigns", "daily_insights"]},
    )
    source.client._http = _mock_http(
        lambda req: httpx.Response(
            200,
            json={"id": "act_12345", "name": "Studio Ads", "currency": "USD"},
            headers={"x-fb-trace-id": "trace-1"},
        )
    )
    ok, error = source.check_connection()
    assert ok is True
    assert error is None

    source.client._http = _mock_http(
        lambda req: httpx.Response(
            401,
            json={
                "error": {
                    "message": "Invalid OAuth access token",
                    "code": 190,
                    "fbtrace_id": "fb-1",
                }
            },
        )
    )
    ok, error = source.check_connection()
    assert ok is False
    assert error is not None and "Invalid OAuth access token" in error


@pytest.mark.asyncio
async def test_meta_ads_pages_flatten_insights_and_paginate() -> None:
    calls: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(str(req.url))
        if "after=cursor-2" in str(req.url):
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "date_start": "2027-01-02",
                            "date_stop": "2027-01-02",
                            "campaign_id": "11",
                            "adset_id": "22",
                            "ad_id": "33",
                            "impressions": "2000",
                            "clicks": "50",
                            "ctr": "2.5",
                            "spend": "40.00",
                            "actions": [
                                {"action_type": "omni_purchase", "value": "2"},
                                {"action_type": "omni_add_to_cart", "value": "7"},
                            ],
                            "action_values": [{"action_type": "omni_purchase", "value": "370.00"}],
                        }
                    ],
                    "paging": {},
                },
            )
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "date_start": "2027-01-01",
                        "date_stop": "2027-01-01",
                        "campaign_id": "11",
                        "adset_id": "22",
                        "ad_id": "33",
                        "impressions": "1000",
                        "clicks": "20",
                        "spend": "25.00",
                        "actions": [{"action_type": "purchase", "value": "1"}],
                        "action_values": [{"action_type": "purchase", "value": "185.00"}],
                        "purchase_roas": [{"action_type": "purchase", "value": "7.4"}],
                    }
                ],
                "paging": {
                    "cursors": {"after": "cursor-2"},
                    "next": "https://graph.facebook.com/next",
                },
            },
        )

    client = MetaAdsClient(META_ADS, lambda _a: "tok", ad_account_id="act_999")
    client._http = _mock_http(handler)
    rows: list[dict[str, Any]] = []
    async for page in client.pages("daily_insights"):
        rows.extend(page)
    assert len(rows) == 2
    assert rows[0]["id"] == "33:2027-01-01"
    assert rows[0]["purchases"] == 1.0
    assert rows[0]["purchase_value"] == 185.0
    assert rows[0]["roas"] == 7.4
    assert rows[1]["id"] == "33:2027-01-02"
    assert rows[1]["add_to_cart"] == 7.0
    assert rows[1]["roas"] == 9.25


def test_meta_ads_writer_validation_guards() -> None:
    writer = MetaAdsWriter()
    with pytest.raises(ConnectorWriteError):
        writer.validate("Campaign", "create", {"name": "Test", "objective": "BAD_OBJ"})
    with pytest.raises(ConnectorWriteError):
        writer.validate(
            "Campaign", "create", {"name": "Test", "objective": "OUTCOME_SALES", "daily_budget": 0}
        )
    with pytest.raises(ConnectorWriteError):
        writer.validate("Ad", "update", {"id": "123/evil", "status": "PAUSED"})
    with pytest.raises(ConnectorWriteError):
        writer.validate("Ad", "update", {"id": "123", "status": "DELETED"})
    with pytest.raises(ConnectorWriteError):
        writer.validate("AdCreative", "create", {"name": "No story"})

    # Valid records pass validation cleanly.
    writer.validate(
        "Campaign",
        "create",
        {"name": "Lent Sales", "objective": "OUTCOME_SALES", "daily_budget": 7500},
    )
    writer.validate(
        "AdSet",
        "create",
        {
            "name": "Broad US 25+",
            "campaign_id": "1001",
            "optimization_goal": "OFFSITE_CONVERSIONS",
            "billing_event": "IMPRESSIONS",
            "targeting": {"geo_locations": {"countries": ["US"]}},
            "daily_budget": 5000,
        },
    )
    writer.validate("Ad", "update", {"id": "3003", "status": "PAUSED"})
    writer.validate("AdCreative", "create", {"name": "Reel 1", "object_story_id": "111_222"})


def test_meta_ads_writer_executes_create_update_and_version_conflict(monkeypatch) -> None:
    writer = MetaAdsWriter()
    requests_seen: list[tuple[str, str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = req.read().decode("utf-8")
        requests_seen.append((req.method, req.url.path, body))
        if req.method == "POST" and req.url.path == f"/{GRAPH_API_VERSION}/act_777/campaigns":
            return httpx.Response(200, json={"id": "9001"})
        if req.method == "GET" and req.url.path == f"/{GRAPH_API_VERSION}/9001":
            return httpx.Response(
                200,
                json={
                    "id": "9001",
                    "name": "Lent",
                    "status": "ACTIVE",
                    "updated_time": "2027-01-05T12:00:00+0000",
                },
            )
        if req.method == "POST" and req.url.path == f"/{GRAPH_API_VERSION}/3003":
            return httpx.Response(200, json={"success": True})
        if req.method == "POST" and req.url.path == f"/{GRAPH_API_VERSION}/act_777/adcreatives":
            return httpx.Response(200, json={"id": "5555"})
        return httpx.Response(400, json={"error": {"message": "Bad param", "code": 100}})

    def fake_build(context: WriteContext, action: str) -> MetaAdsClient:
        c = MetaAdsClient(META_ADS, lambda _a: "tok", ad_account_id="act_777")
        c._http = _mock_http(handler)
        return c

    monkeypatch.setattr(
        "backend.core.connectors.providers.meta_ads.writeback._build_client", fake_build
    )
    ctx = _write_context()

    created = writer.write(
        ctx,
        record_type="Campaign",
        operation="create",
        record={"name": "Lent Push", "objective": "OUTCOME_SALES", "daily_budget": 7500},
        request_id="req-1",
    )
    assert created == {"id": "9001", "status": "PAUSED"}
    assert (
        '"status": "PAUSED"' in requests_seen[-1][2] or '"status":"PAUSED"' in requests_seen[-1][2]
    )
    # The campaign has its own budget, so ad set budget sharing does not apply.
    assert "is_adset_budget_sharing_enabled" not in requests_seen[-1][2]

    paused = writer.write(
        ctx,
        record_type="Ad",
        operation="update",
        record={"id": "3003", "status": "PAUSED"},
        request_id="req-2",
    )
    assert paused == {"id": "3003", "status": "PAUSED"}

    creative = writer.write(
        ctx,
        record_type="AdCreative",
        operation="create",
        record={"name": "Reel Boost", "object_story_id": "123_456"},
        request_id="req-3",
    )
    assert creative == {"id": "5555"}

    # Stale updated_time fails with 409 before sending a mutation.
    with pytest.raises(ConnectorWriteError) as exc_info:
        writer.write(
            ctx,
            record_type="Campaign",
            operation="update",
            record={"id": "9001", "status": "PAUSED", "updated_time": "2027-01-04T00:00:00Z"},
            request_id="req-4",
        )
    assert exc_info.value.status_code == 409


def test_meta_ads_writer_4xx_marks_definitely_not_sent(monkeypatch) -> None:
    writer = MetaAdsWriter()
    monkeypatch.setattr(
        "backend.core.connectors.providers.meta_ads.writeback.write_connection",
        lambda ctx, ctype, action: WriteConnection(
            config={"ad_account_id": "act_123"},
            secrets={"access_token": "tok"},
            account_linked=False,
        ),
    )

    def fake_build(context: WriteContext, action: str) -> MetaAdsClient:
        c = MetaAdsClient(META_ADS, lambda _a: "tok", ad_account_id="act_123")
        c._http = _mock_http(
            lambda req: httpx.Response(400, json={"error": {"message": "Invalid budget"}})
        )
        return c

    monkeypatch.setattr(
        "backend.core.connectors.providers.meta_ads.writeback._build_client", fake_build
    )
    with pytest.raises(ConnectorWriteError) as exc_info:
        writer.write(
            _write_context(),
            record_type="Ad",
            operation="update",
            record={"id": "444", "status": "PAUSED"},
            request_id="req-5",
        )
    assert exc_info.value.provider_details.get("definitely_not_sent") is True


def test_meta_ads_creates_keep_the_approved_budget_and_audience(monkeypatch) -> None:
    """Meta must not share budgets or widen the audience unless the record asks for it."""
    bodies: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(req.read()))
        return httpx.Response(200, json={"id": "9001"})

    def fake_build(context: WriteContext, action: str) -> MetaAdsClient:
        c = MetaAdsClient(META_ADS, lambda _a: "tok", ad_account_id="act_777")
        c._http = _mock_http(handler)
        return c

    monkeypatch.setattr(
        "backend.core.connectors.providers.meta_ads.writeback._build_client", fake_build
    )
    ad_set = {
        "name": "US",
        "campaign_id": "9001",
        "optimization_goal": "LINK_CLICKS",
        "billing_event": "IMPRESSIONS",
        "daily_budget": 5000,
    }
    records = [
        ("Campaign", {"name": "Lent Push", "objective": "OUTCOME_SALES"}),
        ("AdSet", {**ad_set, "targeting": {"age_min": 25}}),
        ("AdSet", {**ad_set, "targeting": {"targeting_automation": {"advantage_audience": 1}}}),
    ]
    for index, (record_type, record) in enumerate(records):
        MetaAdsWriter().write(
            _write_context(),
            record_type=record_type,
            operation="create",
            record=record,
            request_id=f"req-{index}",
        )

    assert bodies[0]["is_adset_budget_sharing_enabled"] is False
    assert bodies[1]["targeting"] == {
        "age_min": 25,
        "targeting_automation": {"advantage_audience": 0},
    }
    assert bodies[2]["targeting"] == {"targeting_automation": {"advantage_audience": 1}}
