"""Declarative record types and validation rules for Wix Stores writebacks."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from backend.core.connectors.providers.rest_api import refuse
from backend.core.connectors.providers.wix.client import validate_wix_id
from backend.core.connectors.writers import WriteField, WriteRecordType

PRODUCT_CREATE_FIELDS = {
    "name",
    "productType",
    "price",
    "description",
    "sku",
    "visible",
    "ribbon",
    "weight",
    "manageVariants",
}
PRODUCT_UPDATE_FIELDS = {
    "id",
    "lastUpdated",
    "name",
    "price",
    "description",
    "sku",
    "visible",
    "ribbon",
    "weight",
    "discount",
}
#: The variant Wix gives a product that has none of its own.
DEFAULT_VARIANT_ID = "00000000-0000-0000-0000-000000000000"
INVENTORY_UPDATE_FIELDS = {"id", "trackQuantity", "inStock", "quantity", "variants"}
FULFILLMENT_CREATE_FIELDS = {
    "order_id",
    "trackingNumber",
    "shippingProvider",
    "trackingLink",
    "lineItems",
}
FULFILLMENT_UPDATE_FIELDS = {
    "order_id",
    "fulfillment_id",
    "trackingNumber",
    "shippingProvider",
    "trackingLink",
}
COUPON_CREATE_FIELDS = {
    "name",
    "code",
    "percentOffRate",
    "moneyOffAmount",
    "freeShipping",
    "active",
    "startTime",
    "expirationTime",
    "usageLimit",
    "limitedToOneItem",
    "minimumSubtotal",
}
COUPON_UPDATE_FIELDS = {
    "id",
    "name",
    "active",
    "expirationTime",
    "usageLimit",
    "minimumSubtotal",
}
COUPON_DELETE_FIELDS = {"id"}

WIX_RECORD_TYPES: tuple[WriteRecordType, ...] = (
    WriteRecordType(
        name="Product",
        label="Store product",
        operations=("create", "update"),
        output_fields=("id", "name"),
        action_labels=(
            ("create", "Create store product"),
            ("update", "Update product price, visibility, or details"),
        ),
        fields=(
            WriteField("id", "Wix product ID.", required_for=("update",), operations=("update",)),
            WriteField("name", "Product title.", required_for=("create",)),
            WriteField(
                "productType",
                "physical or digital (defaults to physical on create).",
                operations=("create",),
            ),
            WriteField("price", "Unit price (number, e.g. 185.00).", required_for=("create",)),
            WriteField("description", "Product description."),
            WriteField("sku", "Product SKU."),
            WriteField("visible", "true to show in storefront (defaults to false on create)."),
            WriteField("ribbon", "Optional storefront ribbon label."),
            WriteField("weight", "Optional shipping weight."),
            WriteField(
                "lastUpdated",
                "Optional reviewed lastUpdated timestamp for optimistic concurrency check.",
                operations=("update",),
            ),
        ),
    ),
    WriteRecordType(
        name="Inventory",
        label="Product inventory",
        operations=("update",),
        output_fields=("id", "inStock"),
        action_labels=(("update", "Update product inventory"),),
        fields=(
            WriteField("id", "Wix inventory item ID.", required_for=("update",)),
            WriteField(
                "trackQuantity",
                "true to track exact stock counts, false for only in or out of stock. Wix "
                "stops tracking the whole product when this is missing.",
                required_for=("update",),
            ),
            WriteField(
                "inStock",
                "true if available for purchase, on a product without variants that does "
                "not track quantity.",
            ),
            WriteField(
                "quantity",
                "Stock count (whole number) of a product without variants; needs "
                "trackQuantity true.",
            ),
            WriteField(
                "variants",
                "Per-variant stock: a JSON list of {variantId, quantity} or "
                "{variantId, inStock}. Use it for products that have variants.",
                kind="list",
            ),
        ),
    ),
    WriteRecordType(
        name="OrderFulfillment",
        label="Order fulfillment",
        operations=("create", "update"),
        output_fields=("order_id", "fulfillment_id"),
        action_labels=(
            ("create", "Fulfill order and add tracking"),
            ("update", "Update order tracking"),
        ),
        fields=(
            WriteField("order_id", "Wix order ID.", required_for=("create", "update")),
            WriteField(
                "fulfillment_id",
                "Existing fulfillment ID.",
                required_for=("update",),
                operations=("update",),
            ),
            WriteField("trackingNumber", "Carrier tracking number."),
            WriteField("shippingProvider", "Carrier name (e.g. usps, ups, fedex)."),
            WriteField("trackingLink", "Optional direct carrier tracking URL."),
            WriteField(
                "lineItems",
                "Optional JSON list of {id, quantity}; defaults to all order line items.",
                kind="list",
                operations=("create",),
            ),
        ),
    ),
    WriteRecordType(
        name="Coupon",
        label="Discount coupon",
        operations=("create", "update", "delete"),
        output_fields=("id",),
        action_labels=(
            ("create", "Create discount coupon"),
            ("update", "Update discount coupon"),
            ("delete", "Delete discount coupon"),
        ),
        fields=(
            WriteField(
                "id",
                "Wix coupon ID.",
                required_for=("update", "delete"),
                operations=("update", "delete"),
            ),
            WriteField("name", "Internal coupon name.", required_for=("create",)),
            WriteField(
                "code",
                "Customer-facing promo code (e.g. LENT10).",
                required_for=("create",),
                operations=("create",),
            ),
            WriteField("percentOffRate", "Percent discount (1-100).", operations=("create",)),
            WriteField("moneyOffAmount", "Fixed dollar discount amount.", operations=("create",)),
            WriteField("freeShipping", "true for free shipping coupon.", operations=("create",)),
            WriteField("active", "true to enable coupon (defaults to true on create)."),
            WriteField(
                "startTime",
                "Optional ISO-8601 time the coupon starts working (defaults to now).",
                operations=("create",),
            ),
            WriteField("expirationTime", "Optional ISO-8601 expiration time."),
            WriteField("usageLimit", "Optional max total redemptions."),
            WriteField(
                "limitedToOneItem",
                "true to discount only one item per order.",
                operations=("create",),
            ),
            WriteField("minimumSubtotal", "Optional minimum order subtotal."),
        ),
    ),
)


def text_field(record: dict[str, Any], field: str, *, required: bool = False) -> str | None:
    value = record.get(field)
    if value is None:
        if required:
            raise refuse(f"{field} is required.")
        return None
    if not isinstance(value, str) or not value.strip():
        raise refuse(f"{field} must be non-empty text.")
    return value.strip()


def wix_id(value: Any, field: str) -> str:
    try:
        return validate_wix_id(value, field)
    except ValueError as exc:
        raise refuse(str(exc)) from exc


def nonneg_number(value: Any, field: str) -> float:
    if isinstance(value, bool):
        raise refuse(f"{field} must be a non-negative number.")
    try:
        num = float(value)
    except (TypeError, ValueError) as exc:
        raise refuse(f"{field} must be a non-negative number.") from exc
    if num < 0:
        raise refuse(f"{field} must be a non-negative number.")
    return num


def nonneg_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise refuse(f"{field} must be a non-negative whole number.")
    text = str(value).strip()
    if not text.isdigit():
        raise refuse(f"{field} must be a non-negative whole number.")
    return int(text)


def bool_val(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise refuse(f"{field} must be true or false.")
    return value


def parse_json_val(value: Any, field: str, expected_type: type) -> Any:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError as exc:
            raise refuse(f"{field} must be valid JSON.") from exc
    if not isinstance(value, expected_type):
        kind = "object" if expected_type is dict else "list"
        raise refuse(f"{field} must be a JSON {kind}.")
    return value


def _check_allowed(record: dict[str, Any], allowed: set[str], label: str) -> None:
    unknown = sorted(set(record) - allowed)
    if unknown:
        raise refuse(
            f"{label} accepts only {', '.join(sorted(allowed))}; remove {', '.join(unknown)}."
        )


def validate_wix_record(record_type: str, operation: str, record: dict[str, Any]) -> None:
    if record_type == "Product":
        _validate_product(operation, record)
    elif record_type == "Inventory":
        _validate_inventory(record)
    elif record_type == "OrderFulfillment":
        _validate_fulfillment(operation, record)
    elif record_type == "Coupon":
        _validate_coupon(operation, record)
    else:
        raise refuse(f"Wix Stores does not support record type {record_type}.")


def _validate_product(operation: str, record: dict[str, Any]) -> None:
    allowed = PRODUCT_CREATE_FIELDS if operation == "create" else PRODUCT_UPDATE_FIELDS
    _check_allowed(record, allowed, f"Product {operation}")
    if operation == "create":
        text_field(record, "name", required=True)
        nonneg_number(record.get("price"), "price")
        if record.get("productType", "physical") not in ("physical", "digital"):
            raise refuse("productType must be 'physical' or 'digital'.")
    else:
        wix_id(record.get("id"), "id")
        if not ({k for k in record if k not in {"id", "lastUpdated"}}):
            raise refuse("Product update requires at least one field to change.")
        if "name" in record:
            text_field(record, "name", required=True)
        if "price" in record:
            nonneg_number(record["price"], "price")
        if "discount" in record and record["discount"] is not None:
            parse_json_val(record["discount"], "discount", dict)
    if "visible" in record:
        bool_val(record["visible"], "visible")
    if "weight" in record and record["weight"] is not None:
        nonneg_number(record["weight"], "weight")


def _validate_inventory(record: dict[str, Any]) -> None:
    _check_allowed(record, INVENTORY_UPDATE_FIELDS, "Inventory update")
    wix_id(record.get("id"), "id")
    if "trackQuantity" not in record:
        raise refuse(
            "Inventory update requires trackQuantity. Wix stops tracking stock for the whole "
            "product when it is missing."
        )
    inventory_variants(record)


def _stock_level(record: dict[str, Any], *, tracked: bool) -> dict[str, Any]:
    """One variant's stock: a count when Wix tracks quantity, otherwise in or out."""
    level: dict[str, Any] = {}
    if record.get("quantity") is not None:
        if not tracked:
            raise refuse("quantity needs trackQuantity true; without it, send inStock.")
        level["quantity"] = nonneg_int(record["quantity"], "quantity")
    if record.get("inStock") is not None:
        level["inStock"] = bool_val(record["inStock"], "inStock")
    return level


def inventory_variants(record: dict[str, Any]) -> list[dict[str, Any]]:
    """The stock changes in Wix's shape, which has levels only per variant."""
    tracked = bool_val(record["trackQuantity"], "trackQuantity")
    level = _stock_level(record, tracked=tracked)
    if record.get("variants") is None:
        return [{"variantId": DEFAULT_VARIANT_ID, **level}] if level else []
    if level:
        raise refuse("Send stock levels either in variants or as quantity/inStock, not both.")
    variants = []
    for entry in parse_json_val(record["variants"], "variants", list):
        if not isinstance(entry, dict) or set(entry) - {"variantId", "quantity", "inStock"}:
            raise refuse("Each variant accepts only variantId, quantity and inStock.")
        stock = _stock_level(entry, tracked=tracked)
        if not stock:
            raise refuse("Each variant needs quantity or inStock.")
        variants.append({"variantId": wix_id(entry.get("variantId"), "variantId"), **stock})
    return variants


def epoch_millis(value: Any, field: str) -> str:
    """Wix's coupon time, from an ISO-8601 time with a zone or milliseconds since 1970."""
    text = str(value).strip()
    if text.isascii() and text.isdigit() and not isinstance(value, bool):
        # Seconds since 1970 would silently mean a day in January 1970.
        if len(text) < 12:
            raise refuse(f"{field} must be in milliseconds since 1970, not seconds.")
        return text
    try:
        moment = datetime.fromisoformat(text)
    except ValueError as exc:
        raise refuse(f"{field} must be an ISO-8601 time or milliseconds since 1970.") from exc
    if moment.tzinfo is None:
        raise refuse(f"{field} needs a time zone, for example 2027-01-31T23:59:59Z.")
    return str(int(moment.timestamp() * 1000))


def _validate_fulfillment(operation: str, record: dict[str, Any]) -> None:
    allowed = FULFILLMENT_CREATE_FIELDS if operation == "create" else FULFILLMENT_UPDATE_FIELDS
    _check_allowed(record, allowed, f"OrderFulfillment {operation}")
    wix_id(record.get("order_id"), "order_id")
    if operation == "update":
        wix_id(record.get("fulfillment_id"), "fulfillment_id")
        if not any(record.get(f) for f in ("trackingNumber", "shippingProvider", "trackingLink")):
            raise refuse("OrderFulfillment update requires tracking info.")
    elif record.get("lineItems") is not None:
        parse_json_val(record["lineItems"], "lineItems", list)


def _validate_coupon(operation: str, record: dict[str, Any]) -> None:
    if operation == "delete":
        _check_allowed(record, COUPON_DELETE_FIELDS, "Coupon delete")
        wix_id(record.get("id"), "id")
        return
    allowed = COUPON_CREATE_FIELDS if operation == "create" else COUPON_UPDATE_FIELDS
    _check_allowed(record, allowed, f"Coupon {operation}")
    if operation == "create":
        text_field(record, "name", required=True)
        text_field(record, "code", required=True)
        specs = [
            record.get("percentOffRate") is not None,
            record.get("moneyOffAmount") is not None,
            record.get("freeShipping") is True,
        ]
        if sum(specs) != 1:
            raise refuse(
                "Coupon create requires exactly one of percentOffRate, moneyOffAmount, "
                "or freeShipping=true."
            )
        if record.get("percentOffRate") is not None:
            pct = nonneg_number(record["percentOffRate"], "percentOffRate")
            if pct <= 0 or pct > 100:
                raise refuse("percentOffRate must be greater than 0 and at most 100.")
        if record.get("moneyOffAmount") is not None:
            if nonneg_number(record["moneyOffAmount"], "moneyOffAmount") <= 0:
                raise refuse("moneyOffAmount must be greater than 0.")
    else:
        wix_id(record.get("id"), "id")
        if not ({k for k in record if k != "id"}):
            raise refuse("Coupon update requires at least one field to change.")
    for field in ("startTime", "expirationTime"):
        if record.get(field) is not None:
            epoch_millis(record[field], field)
    if "active" in record:
        bool_val(record["active"], "active")
    if "usageLimit" in record and record["usageLimit"] is not None:
        nonneg_int(record["usageLimit"], "usageLimit")
    if "minimumSubtotal" in record and record["minimumSubtotal"] is not None:
        nonneg_number(record["minimumSubtotal"], "minimumSubtotal")
