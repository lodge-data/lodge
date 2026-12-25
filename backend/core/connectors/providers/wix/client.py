"""Wix eCommerce & Stores REST API client scoped to one Wix site."""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator
from typing import Any

from backend.core.connectors.providers.rest_api import (
    ProviderApi,
    ProviderClient,
    TokenReader,
)

PAGE_SIZE = 100
MAX_PAGES = 200

_SITE_ID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\Z"
)
_WIX_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}\Z")


def validate_site_id(value: Any) -> str:
    """Validate a Wix site UUID to prevent header or path injection."""
    if not isinstance(value, str) or not _SITE_ID_RE.fullmatch(value.strip()):
        raise ValueError("site_id must be a valid Wix Site ID (UUID format).")
    return value.strip().lower()


def validate_wix_id(value: Any, field: str) -> str:
    """Validate a Wix entity ID (product, order, inventory item, fulfillment, coupon)."""
    if not isinstance(value, str) or not _WIX_ID_RE.fullmatch(value.strip()):
        raise ValueError(f"{field} must be a valid Wix ID.")
    return value.strip()


def _error_detail(body: Any) -> str:
    if not isinstance(body, dict):
        return ""
    parts = []
    if body.get("message"):
        parts.append(str(body["message"]))
    details = body.get("details")
    if isinstance(details, dict):
        app_err = details.get("applicationError")
        if isinstance(app_err, dict) and app_err.get("description"):
            parts.append(str(app_err["description"]))
        val_err = details.get("validationError")
        if isinstance(val_err, dict) and val_err.get("fieldViolations"):
            parts.append(str(val_err["fieldViolations"]))
    return "; ".join(parts)


WIX = ProviderApi(
    connector_type="wix",
    display_name="Wix Stores",
    origin="https://www.wixapis.com",
    request_id_headers=("x-wix-request-id", "x-seen-by"),
    error_detail=_error_detail,
)

OBJECTS: dict[str, tuple[str, str]] = {
    "orders": ("Orders", "/ecom/v1/orders/search"),
    "order_items": ("Order Items", "/ecom/v1/orders/search"),
    "products": ("Products", "/stores/v1/products/query"),
    "inventory": ("Inventory", "/stores/v2/inventoryItems/query"),
    "collections": ("Collections", "/stores/v1/collections/query"),
    "coupons": ("Coupons", "/stores/v2/coupons/query"),
}
DEFAULT_OBJECTS = ["orders", "order_items", "products", "inventory"]


def _amount(obj: Any) -> float | None:
    if isinstance(obj, dict):
        raw = obj.get("amount")
    else:
        raw = obj
    if raw in (None, ""):
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _flatten_order(order: dict[str, Any]) -> dict[str, Any]:
    summary = _as_dict(order.get("priceSummary"))
    buyer = _as_dict(order.get("buyerInfo"))
    billing = _as_dict(order.get("billingInfo"))
    contact = _as_dict(billing.get("contactDetails"))
    shipping = _as_dict(order.get("shippingInfo"))
    logistics = _as_dict(shipping.get("logistics"))
    dest = _as_dict(logistics.get("shippingDestination"))
    addr = _as_dict(dest.get("address"))
    channel = _as_dict(order.get("channelInfo"))
    items = _as_list(order.get("lineItems"))
    buyer_name = " ".join(
        p
        for p in (
            str(contact.get("firstName") or "").strip(),
            str(contact.get("lastName") or "").strip(),
        )
        if p
    )
    return {
        "id": str(order.get("id") or ""),
        "number": order.get("number"),
        "createdDate": order.get("createdDate"),
        "updatedDate": order.get("updatedDate"),
        "status": order.get("status"),
        "paymentStatus": order.get("paymentStatus"),
        "fulfillmentStatus": order.get("fulfillmentStatus"),
        "currency": order.get("currency"),
        "subtotal": _amount(summary.get("subtotal")),
        "shipping": _amount(summary.get("shipping")),
        "tax": _amount(summary.get("tax")),
        "discount": _amount(summary.get("discount")),
        "total": _amount(summary.get("total")),
        "buyer_email": buyer.get("email"),
        "buyer_name": buyer_name or None,
        "shipping_city": addr.get("city"),
        "shipping_state": addr.get("subdivision"),
        "shipping_country": addr.get("country"),
        "channel_type": channel.get("type"),
        "line_item_count": len(items),
        "raw": order,
    }


def _flatten_order_items(order: dict[str, Any]) -> list[dict[str, Any]]:
    order_id = str(order.get("id") or "")
    items = _as_list(order.get("lineItems"))
    rows: list[dict[str, Any]] = []
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("id") or idx)
        product_name = item.get("productName")
        if isinstance(product_name, dict):
            product_name = product_name.get("original") or product_name.get("translated")
        catalog = _as_dict(item.get("catalogReference"))
        physical = _as_dict(item.get("physicalProperties"))
        rows.append(
            {
                "id": f"{order_id}:{item_id}",
                "order_id": order_id,
                "order_number": order.get("number"),
                "createdDate": order.get("createdDate"),
                "paymentStatus": order.get("paymentStatus"),
                "fulfillmentStatus": order.get("fulfillmentStatus"),
                "line_item_id": item_id,
                "product_id": catalog.get("catalogItemId"),
                "sku": physical.get("sku"),
                "product_name": product_name,
                "quantity": item.get("quantity"),
                "unit_price": _amount(item.get("price")),
                "total_price": _amount(
                    item.get("totalPriceAfterTax") or item.get("totalPriceBeforeTax")
                ),
                "currency": order.get("currency"),
                "description_lines": item.get("descriptionLines") or [],
            }
        )
    return rows


def _flatten_product(product: dict[str, Any]) -> dict[str, Any]:
    price_data = _as_dict(product.get("priceData"))
    stock = _as_dict(product.get("stock"))
    return {
        "id": str(product.get("id") or ""),
        "name": product.get("name"),
        "slug": product.get("slug"),
        "visible": product.get("visible"),
        "productType": product.get("productType"),
        "sku": product.get("sku"),
        "price": _amount(price_data.get("price")),
        "discounted_price": _amount(price_data.get("discountedPrice")),
        "currency": price_data.get("currency"),
        "in_stock": stock.get("inStock"),
        "quantity": stock.get("quantity"),
        "track_inventory": stock.get("trackInventory"),
        "manage_variants": product.get("manageVariants"),
        "ribbon": product.get("ribbon"),
        "lastUpdated": product.get("lastUpdated"),
        "raw": product,
    }


class WixClient(ProviderClient):
    """Wix REST API client authenticated by API Key + ``wix-site-id`` header."""

    def __init__(
        self,
        api: ProviderApi,
        token: TokenReader,
        *,
        site_id: str,
        **kwargs: Any,
    ) -> None:
        super().__init__(api, token, **kwargs)
        self.site_id = validate_site_id(site_id)

    def _headers(self, token: str) -> dict[str, str]:
        # Wix Account API Keys go verbatim in Authorization (no Bearer prefix).
        return {
            "Authorization": token.strip(),
            "wix-site-id": self.site_id,
            "Accept": "application/json",
        }

    def probe_store(self) -> dict[str, Any]:
        body = self.read(
            "POST",
            "/stores/v1/products/query",
            body={"query": {"paging": {"limit": 1}}},
        )
        if not isinstance(body, dict) or "products" not in body:
            raise WIX.fail("Wix Stores returned a malformed product query response.", response=body)
        return body

    def get_product(self, product_id: str) -> dict[str, Any]:
        safe_id = validate_wix_id(product_id, "id")
        body = self.read("GET", f"/stores/v1/products/{safe_id}")
        product = body.get("product") if isinstance(body, dict) else None
        if not isinstance(product, dict) or not product.get("id"):
            raise WIX.fail("Wix Stores returned a malformed product.", response=body)
        return product

    def get_order(self, order_id: str) -> dict[str, Any]:
        safe_id = validate_wix_id(order_id, "order_id")
        body = self.read("GET", f"/ecom/v1/orders/{safe_id}")
        order = body.get("order") if isinstance(body, dict) else None
        if not isinstance(order, dict) or not order.get("id"):
            raise WIX.fail("Wix eCommerce returned a malformed order.", response=body)
        return order

    async def pages(self, object_type: str) -> AsyncIterator[list[dict[str, Any]]]:
        if object_type in ("orders", "order_items"):
            async for batch in self._order_pages(items_only=(object_type == "order_items")):
                yield batch
            return
        if object_type == "products":
            async for batch in self._query_pages(
                "/stores/v1/products/query", "products", transform=_flatten_product
            ):
                yield batch
            return
        if object_type == "inventory":
            async for batch in self._query_pages(
                "/stores/v2/inventoryItems/query", "inventoryItems"
            ):
                yield batch
            return
        if object_type == "collections":
            async for batch in self._query_pages("/stores/v1/collections/query", "collections"):
                yield batch
            return
        if object_type == "coupons":
            async for batch in self._query_pages("/stores/v2/coupons/query", "coupons"):
                yield batch
            return
        raise ValueError(f"Unsupported Wix stream: {object_type}")

    async def _order_pages(self, *, items_only: bool) -> AsyncIterator[list[dict[str, Any]]]:
        cursor: str | None = None
        seen_cursors: set[str] = set()
        for _ in range(MAX_PAGES):
            paging: dict[str, Any] = {"limit": PAGE_SIZE}
            if cursor is not None:
                paging["cursor"] = cursor
            body = await asyncio.to_thread(
                self.read,
                "POST",
                "/ecom/v1/orders/search",
                body={"search": {"cursorPaging": paging}},
            )
            if not isinstance(body, dict) or not isinstance(body.get("orders"), list):
                raise WIX.fail("Wix eCommerce returned malformed orders data.", response=body)
            orders = [o for o in body["orders"] if isinstance(o, dict)]
            if items_only:
                rows: list[dict[str, Any]] = []
                for order in orders:
                    rows.extend(_flatten_order_items(order))
            else:
                rows = [_flatten_order(order) for order in orders]
            if rows:
                yield rows
            meta = _as_dict(body.get("metadata"))
            cursors = _as_dict(meta.get("cursors"))
            next_cursor = cursors.get("next")
            if not meta.get("hasNext") or not isinstance(next_cursor, str) or not next_cursor:
                return
            if next_cursor in seen_cursors:
                raise WIX.fail("Wix eCommerce repeated a pagination cursor; sync aborted.")
            seen_cursors.add(next_cursor)
            cursor = next_cursor
        raise WIX.fail(f"Wix eCommerce exceeded {MAX_PAGES} order pages.")

    async def _query_pages(
        self,
        path: str,
        list_key: str,
        *,
        transform: Any = None,
    ) -> AsyncIterator[list[dict[str, Any]]]:
        offset = 0
        for _ in range(MAX_PAGES):
            body = await asyncio.to_thread(
                self.read,
                "POST",
                path,
                body={"query": {"paging": {"limit": PAGE_SIZE, "offset": offset}}},
            )
            if not isinstance(body, dict) or not isinstance(body.get(list_key), list):
                raise WIX.fail(f"Wix Stores returned malformed {list_key} data.", response=body)
            raw_items = [item for item in body[list_key] if isinstance(item, dict)]
            rows = [transform(item) for item in raw_items] if transform else raw_items
            if rows:
                yield rows
            if len(raw_items) < PAGE_SIZE:
                return
            offset += len(raw_items)
        raise WIX.fail(f"Wix Stores exceeded {MAX_PAGES} pages for {list_key}.")
