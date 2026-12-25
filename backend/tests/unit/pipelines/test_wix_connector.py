"""Unit tests for the Wix Stores connector source, client, and writebacks."""

from __future__ import annotations

import json
import uuid
from typing import Any

import httpx
import pytest

from backend.core.connectors.providers.wix.client import WIX, WixClient, validate_site_id
from backend.core.connectors.providers.wix.writeback import WixWriter
from backend.core.connectors.sources.wix import WixSource
from backend.core.connectors.writers import ConnectorWriteError, WriteContext

pytestmark = pytest.mark.unit

SITE_UUID = "a0000127-0000-4000-b000-000000000127"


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


def test_site_id_validation_blocks_injection() -> None:
    assert validate_site_id(SITE_UUID.upper()) == SITE_UUID
    for bad in ("", "not-a-uuid", f"{SITE_UUID}\r\nX-Evil: 1", 123):
        with pytest.raises(ValueError):
            validate_site_id(bad)


def test_wix_spec_headers_and_check_connection() -> None:
    spec = WixSource.spec()
    assert spec.connector_type == "wix"
    assert spec.supports_oauth is False
    assert "site_id" in spec.config_schema["required"]
    assert "api_key" in spec.credentials_schema["required"]

    seen_headers: dict[str, str] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen_headers.update(dict(req.headers))
        return httpx.Response(200, json={"products": []})

    source = WixSource({"api_key": "IST.secret.key"}, {"site_id": SITE_UUID})
    source.client._http = _mock_http(handler)
    ok, err = source.check_connection()
    assert ok is True
    assert err is None
    assert seen_headers["authorization"] == "IST.secret.key"
    assert seen_headers["wix-site-id"] == SITE_UUID


@pytest.mark.asyncio
async def test_wix_orders_and_order_items_flatten_with_cursor_pagination() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.read().decode("utf-8"))
        cursor = body.get("search", {}).get("cursorPaging", {}).get("cursor")
        if cursor == "next-1":
            return httpx.Response(
                200,
                json={
                    "orders": [
                        {
                            "id": "ord-2",
                            "number": "1002",
                            "createdDate": "2027-01-03T10:00:00Z",
                            "status": "APPROVED",
                            "paymentStatus": "PAID",
                            "fulfillmentStatus": "FULFILLED",
                            "currency": "USD",
                            "priceSummary": {
                                "subtotal": {"amount": "185.00"},
                                "total": {"amount": "185.00"},
                            },
                            "buyerInfo": {"email": "buyer2@example.com"},
                            "lineItems": [
                                {
                                    "id": "li-2",
                                    "productName": {"original": "Framed Print 16x20"},
                                    "quantity": 1,
                                    "price": {"amount": "185.00"},
                                    "totalPriceAfterTax": {"amount": "185.00"},
                                    "catalogReference": {"catalogItemId": "prod-framed"},
                                    "physicalProperties": {"sku": "LOC-1620-FR"},
                                }
                            ],
                        }
                    ],
                    "metadata": {"hasNext": False},
                },
            )
        return httpx.Response(
            200,
            json={
                "orders": [
                    {
                        "id": "ord-1",
                        "number": "1001",
                        "createdDate": "2027-01-02T10:00:00Z",
                        "status": "APPROVED",
                        "paymentStatus": "PAID",
                        "fulfillmentStatus": "NOT_FULFILLED",
                        "currency": "USD",
                        "priceSummary": {
                            "subtotal": {"amount": "80.00"},
                            "shipping": {"amount": "10.00"},
                            "total": {"amount": "90.00"},
                        },
                        "buyerInfo": {"email": "buyer1@example.com"},
                        "billingInfo": {"contactDetails": {"firstName": "Jane", "lastName": "Doe"}},
                        "shippingInfo": {
                            "logistics": {
                                "shippingDestination": {
                                    "address": {
                                        "city": "Madison",
                                        "subdivision": "US-WI",
                                        "country": "US",
                                    }
                                }
                            }
                        },
                        "lineItems": [
                            {
                                "id": "li-1",
                                "productName": {"original": "Print 11x14"},
                                "quantity": 2,
                                "price": {"amount": "40.00"},
                                "totalPriceBeforeTax": {"amount": "80.00"},
                                "catalogReference": {"catalogItemId": "prod-1114"},
                                "physicalProperties": {"sku": "LOC-1114"},
                            }
                        ],
                    }
                ],
                "metadata": {"hasNext": True, "cursors": {"next": "next-1"}},
            },
        )

    client = WixClient(WIX, lambda _a: "IST.key", site_id=SITE_UUID)
    client._http = _mock_http(handler)

    orders = [row async for page in client.pages("orders") for row in page]
    assert [o["id"] for o in orders] == ["ord-1", "ord-2"]
    assert orders[0]["total"] == 90.0
    assert orders[0]["buyer_name"] == "Jane Doe"
    assert orders[0]["shipping_city"] == "Madison"

    items = [row async for page in client.pages("order_items") for row in page]
    assert [i["id"] for i in items] == ["ord-1:li-1", "ord-2:li-2"]
    assert items[0]["sku"] == "LOC-1114"
    assert items[1]["unit_price"] == 185.0


def test_wix_writer_validation_guards() -> None:
    writer = WixWriter()
    with pytest.raises(ConnectorWriteError):
        writer.validate("Product", "create", {"name": "Framed", "price": -5})
    with pytest.raises(ConnectorWriteError):
        writer.validate("Product", "update", {"id": "../escape", "price": 100})
    with pytest.raises(ConnectorWriteError):
        writer.validate(
            "Inventory", "update", {"id": "inv-1", "trackQuantity": True, "quantity": -1}
        )
    with pytest.raises(ConnectorWriteError, match="requires trackQuantity"):
        writer.validate("Inventory", "update", {"id": "inv-1", "quantity": 5})
    with pytest.raises(ConnectorWriteError):
        writer.validate(
            "Coupon",
            "create",
            {"name": "Bad", "code": "BAD", "percentOffRate": 10, "moneyOffAmount": 5},
        )
    with pytest.raises(ConnectorWriteError):
        writer.validate(
            "OrderFulfillment", "update", {"order_id": "ord-1", "fulfillment_id": "f-1"}
        )

    writer.validate("Product", "create", {"name": "Framed Print", "price": 185})
    writer.validate("Inventory", "update", {"id": "inv-1", "trackQuantity": True, "quantity": 25})
    writer.validate(
        "OrderFulfillment", "create", {"order_id": "ord-1", "trackingNumber": "9400123"}
    )
    writer.validate(
        "Coupon", "create", {"name": "Lent 10%", "code": "LENT10", "percentOffRate": 10}
    )
    writer.validate("Coupon", "delete", {"id": "coup-1"})


def test_wix_writer_executes_all_record_types(monkeypatch) -> None:
    writer = WixWriter()
    sent: list[tuple[str, str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        raw = req.read().decode("utf-8")
        body = json.loads(raw) if raw else None
        sent.append((req.method, req.url.path, body))
        if req.method == "POST" and req.url.path == "/stores/v1/products":
            return httpx.Response(
                200, json={"product": {"id": "prod-new", "name": body["product"]["name"]}}
            )
        if req.method == "GET" and req.url.path == "/stores/v1/products/prod-new":
            return httpx.Response(
                200, json={"product": {"id": "prod-new", "lastUpdated": "2027-01-05T10:00:00Z"}}
            )
        if req.method == "PATCH" and req.url.path == "/stores/v2/inventoryItems/inv-1":
            return httpx.Response(200, json={})
        if req.method == "GET" and req.url.path == "/ecom/v1/orders/ord-1":
            return httpx.Response(
                200,
                json={"order": {"id": "ord-1", "lineItems": [{"id": "li-1", "quantity": 2}]}},
            )
        if (
            req.method == "POST"
            and req.url.path == "/ecom/v1/fulfillments/orders/ord-1/create-fulfillment"
        ):
            return httpx.Response(200, json={"fulfillmentId": "ful-99"})
        if req.method == "POST" and req.url.path == "/stores/v2/coupons":
            return httpx.Response(200, json={"id": "coup-10"})
        if req.method == "DELETE" and req.url.path == "/stores/v2/coupons/coup-10":
            return httpx.Response(204)
        return httpx.Response(404, json={"message": "Not found"})

    def fake_build(context: WriteContext, action: str) -> WixClient:
        c = WixClient(WIX, lambda _a: "IST.key", site_id=SITE_UUID)
        c._http = _mock_http(handler)
        return c

    monkeypatch.setattr("backend.core.connectors.providers.wix.writeback._build_client", fake_build)
    ctx = _write_context()

    created = writer.write(
        ctx,
        record_type="Product",
        operation="create",
        record={"name": "Sacred Pair Bundle", "price": 70},
        request_id="req-1",
    )
    assert created == {"id": "prod-new", "name": "Sacred Pair Bundle"}
    assert sent[-1][2]["product"]["visible"] is False

    # Optimistic concurrency conflict on stale lastUpdated.
    with pytest.raises(ConnectorWriteError) as conflict:
        writer.write(
            ctx,
            record_type="Product",
            operation="update",
            record={"id": "prod-new", "price": 75, "lastUpdated": "2027-01-01T00:00:00Z"},
            request_id="req-2",
        )
    assert conflict.value.status_code == 409

    inv = writer.write(
        ctx,
        record_type="Inventory",
        operation="update",
        record={"id": "inv-1", "trackQuantity": True, "inStock": True, "quantity": 50},
        request_id="req-3",
    )
    assert inv == {"id": "inv-1", "inStock": True}
    assert sent[-1][2]["inventoryItem"] == {
        "trackQuantity": True,
        "variants": [
            {"variantId": "00000000-0000-0000-0000-000000000000", "quantity": 50, "inStock": True}
        ],
    }

    ful = writer.write(
        ctx,
        record_type="OrderFulfillment",
        operation="create",
        record={"order_id": "ord-1", "trackingNumber": "9400111", "shippingProvider": "usps"},
        request_id="req-4",
    )
    assert ful == {"order_id": "ord-1", "fulfillment_id": "ful-99"}
    assert sent[-1][2]["fulfillment"]["lineItems"] == [{"id": "li-1", "quantity": 2}]

    coup = writer.write(
        ctx,
        record_type="Coupon",
        operation="create",
        record={"name": "Welcome 10%", "code": "WELCOME10", "percentOffRate": 10},
        request_id="req-5",
    )
    assert coup == {"id": "coup-10"}

    deleted = writer.write(
        ctx,
        record_type="Coupon",
        operation="delete",
        record={"id": "coup-10"},
        request_id="req-6",
    )
    assert deleted == {"id": "coup-10", "deleted": True}


@pytest.fixture
def wix_requests(monkeypatch) -> list[tuple[str, str, Any]]:
    """Every request the writer sends; Wix answers with an id."""
    sent: list[tuple[str, str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        raw = req.read().decode("utf-8")
        sent.append((req.method, req.url.path, json.loads(raw) if raw else None))
        return httpx.Response(200, json={"id": "coup-1"})

    def fake_build(context: WriteContext, action: str) -> WixClient:
        client = WixClient(WIX, lambda _a: "IST.key", site_id=SITE_UUID)
        client._http = _mock_http(handler)
        return client

    monkeypatch.setattr("backend.core.connectors.providers.wix.writeback._build_client", fake_build)
    return sent


def _write(record_type: str, operation: str, record: dict[str, Any]) -> None:
    writer = WixWriter()
    writer.validate(record_type, operation, record)
    writer.write(
        _write_context(),
        record_type=record_type,
        operation=operation,
        record=record,
        request_id="req",
    )


def test_wix_tracking_update_uses_the_fulfillment_address(wix_requests) -> None:
    _write(
        "OrderFulfillment",
        "update",
        {"order_id": "ord-1", "fulfillment_id": "ful-9", "trackingNumber": "9400"},
    )
    assert wix_requests == [
        (
            "PATCH",
            "/ecom/v1/fulfillments/ful-9/orders/ord-1",
            {"fulfillment": {"trackingInfo": {"trackingNumber": "9400"}}},
        )
    ]


def test_wix_stock_levels_are_sent_per_variant(wix_requests) -> None:
    variants = [{"variantId": "var-1", "quantity": 3}, {"variantId": "var-2", "quantity": 0}]
    _write("Inventory", "update", {"id": "inv-1", "trackQuantity": True, "variants": variants})
    _write("Inventory", "update", {"id": "inv-1", "trackQuantity": False})
    assert [body["inventoryItem"] for _, _, body in wix_requests] == [
        {"trackQuantity": True, "variants": variants},
        {"trackQuantity": False},
    ]


@pytest.mark.parametrize(
    "record",
    [
        {"trackQuantity": False, "quantity": 5},
        {"trackQuantity": True, "quantity": 5, "variants": [{"variantId": "v", "quantity": 1}]},
        {"trackQuantity": True, "variants": [{"quantity": 1}]},
        {"trackQuantity": True, "variants": [{"variantId": "v"}]},
        {"trackQuantity": True, "variants": [{"variantId": "v", "stock": 1}]},
    ],
)
def test_wix_refuses_stock_it_would_misread(record) -> None:
    with pytest.raises(ConnectorWriteError):
        WixWriter().validate("Inventory", "update", {"id": "inv-1", **record})


def test_wix_coupons_send_times_in_milliseconds_and_one_reach(wix_requests) -> None:
    base = {"name": "Ten off", "code": "TEN"}
    _write(
        "Coupon",
        "create",
        {
            **base,
            "percentOffRate": 10,
            "startTime": "2027-01-01T00:00:00Z",
            "expirationTime": "2027-02-01T01:00:00+01:00",
        },
    )
    _write("Coupon", "create", {**base, "moneyOffAmount": 5, "minimumSubtotal": 50})
    _write("Coupon", "create", {**base, "freeShipping": True})
    _write("Coupon", "update", {"id": "coup-1", "expirationTime": 1801440000000})

    first, minimum, shipping, updated = (body["specification"] for _, _, body in wix_requests)
    assert (first["startTime"], first["expirationTime"]) == ("1798761600000", "1801440000000")
    assert first["scope"] == {"namespace": "stores"}
    # Wix takes a scope or a minimum subtotal, and no scope on free shipping.
    assert minimum["minimumSubtotal"] == 50 and "scope" not in minimum
    assert "scope" not in shipping
    # Wix refuses a coupon with no start.
    assert minimum["startTime"].isdigit() and len(minimum["startTime"]) == 13
    assert updated == {"expirationTime": "1801440000000"}


@pytest.mark.parametrize("value", ["next week", "2027-01-01T00:00:00", 1798761600])
def test_wix_refuses_an_ambiguous_coupon_time(value) -> None:
    with pytest.raises(ConnectorWriteError):
        WixWriter().validate("Coupon", "update", {"id": "coup-1", "expirationTime": value})
