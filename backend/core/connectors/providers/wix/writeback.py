"""Wix Stores products, inventory, order fulfillments, and coupons as a writer.

Products default to ``visible=False`` on create so new SKUs or bundles stay
hidden until reviewed. All IDs are validated against Wix's identifier format,
and every mutating request runs under Lodge's dispatch fence.
"""

from __future__ import annotations

import time
from typing import Any

from backend.core.connectors.providers.rest_api import (
    ProviderApiError,
    refuse,
    require_version,
)
from backend.core.connectors.providers.wix.client import WIX, WixClient, validate_site_id
from backend.core.connectors.providers.wix.schema import (
    WIX_RECORD_TYPES,
    bool_val,
    epoch_millis,
    inventory_variants,
    nonneg_int,
    nonneg_number,
    parse_json_val,
    text_field,
    validate_wix_record,
    wix_id,
)
from backend.core.connectors.writers import (
    ConnectorWriteError,
    WriteContext,
    record_digest,
    register_writer,
    write_action,
)
from backend.core.connectors.writers.connection import write_connection


def _write_error(exc: ProviderApiError) -> ConnectorWriteError:
    err = exc.write_error()
    err.provider_details["definitely_not_sent"] = bool(
        exc.status_code is not None and 400 <= exc.status_code < 500 and exc.status_code != 408
    )
    return err


def _build_client(context: WriteContext, action: str) -> WixClient:
    conn = write_connection(context, "wix", action)
    try:
        site_id = validate_site_id(conn.config.get("site_id"))
    except ValueError as exc:
        raise refuse(str(exc)) from exc
    api_key = conn.secrets.get("api_key")
    if not isinstance(api_key, str) or not api_key.strip():
        raise ConnectorWriteError(
            "Reconnect Wix Stores: the connection has no API key.",
            status_code=401,
            provider_details={"definitely_not_sent": True},
        )
    return WixClient(
        WIX,
        lambda _action: api_key.strip(),
        site_id=site_id,
        connector_id=context.connector_id,
        project_id=context.project_id,
        tenant_id=context.tenant_id,
        session_factory=context.session_factory,
    )


class WixWriter:
    connector_type = "wix"
    requires_dispatch_fence = True
    record_types = WIX_RECORD_TYPES

    def validate(self, record_type: str, operation: str, record: dict[str, Any]) -> None:
        validate_wix_record(record_type, operation, record)

    def receipt_key(
        self,
        *,
        record_type: str,
        operation: str,
        record: dict[str, Any],
        target_key: str,
        request_key: str,
    ) -> str:
        if operation == "create":
            return target_key
        object_id = str(record.get("id") or record.get("order_id") or target_key)
        return f"wix:{record_type}:{operation}:{object_id}:{record_digest(record)}:{request_key}"

    def account_identity(self, context: WriteContext) -> str:
        conn = write_connection(context, "wix", "read")
        try:
            site_id = validate_site_id(conn.config.get("site_id"))
        except ValueError as exc:
            raise refuse(str(exc)) from exc
        return f"wix:{site_id}"

    def write(
        self,
        context: WriteContext,
        *,
        record_type: str,
        operation: str,
        record: dict[str, Any],
        request_id: str,
    ) -> dict[str, Any]:
        del request_id
        action = write_action("wix", record_type, operation)
        client = _build_client(context, action)
        try:
            if record_type == "Product":
                return self._write_product(client, context, action, operation, record)
            if record_type == "Inventory":
                return self._write_inventory(client, context, action, record)
            if record_type == "OrderFulfillment":
                return self._write_fulfillment(client, context, action, operation, record)
            if record_type == "Coupon":
                return self._write_coupon(client, context, action, operation, record)
            raise refuse(f"Wix Stores does not support record type {record_type}.")
        except ProviderApiError as exc:
            raise _write_error(exc) from exc
        finally:
            client.close()

    @staticmethod
    def _write_product(
        client: WixClient,
        context: WriteContext,
        action: str,
        operation: str,
        record: dict[str, Any],
    ) -> dict[str, Any]:
        if operation == "create":
            product: dict[str, Any] = {
                "name": text_field(record, "name", required=True),
                "productType": record.get("productType", "physical"),
                "priceData": {"price": nonneg_number(record["price"], "price")},
                "visible": bool_val(record.get("visible", False), "visible"),
            }
            for field in ("description", "sku", "ribbon"):
                if record.get(field) is not None:
                    product[field] = str(record[field])
            if record.get("weight") is not None:
                product["weight"] = nonneg_number(record["weight"], "weight")
            if "manageVariants" in record:
                product["manageVariants"] = bool_val(record["manageVariants"], "manageVariants")
            data = client.write(
                "POST",
                "/stores/v1/products",
                action=action,
                before_write=context.before_write,
                body={"product": product},
            )
            created = data.get("product") if isinstance(data, dict) else None
            if not isinstance(created, dict) or not created.get("id"):
                raise ConnectorWriteError(
                    "Wix Stores did not confirm the product id.", response=data
                )
            return {"id": str(created["id"]), "name": str(created.get("name") or product["name"])}
        product_id = wix_id(record["id"], "id")
        if record.get("lastUpdated"):
            current = client.get_product(product_id)
            require_version(WIX, current, str(record["lastUpdated"]), "lastUpdated")
        patch: dict[str, Any] = {}
        if "name" in record:
            patch["name"] = text_field(record, "name", required=True)
        if "price" in record:
            patch["priceData"] = {"price": nonneg_number(record["price"], "price")}
        for field in ("description", "sku", "ribbon"):
            if field in record and record[field] is not None:
                patch[field] = str(record[field])
        if "visible" in record:
            patch["visible"] = bool_val(record["visible"], "visible")
        if "weight" in record and record["weight"] is not None:
            patch["weight"] = nonneg_number(record["weight"], "weight")
        if "discount" in record and record["discount"] is not None:
            patch["discount"] = parse_json_val(record["discount"], "discount", dict)
        data = client.write(
            "PATCH",
            f"/stores/v1/products/{product_id}",
            action=action,
            before_write=context.before_write,
            body={"product": patch},
        )
        raw_updated = data.get("product") if isinstance(data, dict) else None
        updated = raw_updated if isinstance(raw_updated, dict) else {}
        return {"id": product_id, "name": str(updated.get("name") or patch.get("name") or "")}

    @staticmethod
    def _write_inventory(
        client: WixClient,
        context: WriteContext,
        action: str,
        record: dict[str, Any],
    ) -> dict[str, Any]:
        item_id = wix_id(record["id"], "id")
        item: dict[str, Any] = {
            "trackQuantity": bool_val(record["trackQuantity"], "trackQuantity"),
        }
        variants = inventory_variants(record)
        if variants:
            item["variants"] = variants
        client.write(
            "PATCH",
            f"/stores/v2/inventoryItems/{item_id}",
            action=action,
            before_write=context.before_write,
            body={"inventoryItem": item},
        )
        return {"id": item_id, "inStock": record.get("inStock")}

    @staticmethod
    def _write_fulfillment(
        client: WixClient,
        context: WriteContext,
        action: str,
        operation: str,
        record: dict[str, Any],
    ) -> dict[str, Any]:
        order_id = wix_id(record["order_id"], "order_id")
        tracking = {
            k: str(record[k]).strip()
            for k in ("trackingNumber", "shippingProvider", "trackingLink")
            if record.get(k)
        }
        if operation == "create":
            raw_items = record.get("lineItems")
            if raw_items is not None:
                line_items = parse_json_val(raw_items, "lineItems", list)
            else:
                order = client.get_order(order_id)
                line_items = [
                    {"id": str(li["id"]), "quantity": int(li.get("quantity") or 1)}
                    for li in (order.get("lineItems") or [])
                    if isinstance(li, dict) and li.get("id")
                ]
                if not line_items:
                    raise refuse("Wix order has no line items to fulfill.")
            fulfillment: dict[str, Any] = {"lineItems": line_items}
            if tracking:
                fulfillment["trackingInfo"] = tracking
            data = client.write(
                "POST",
                f"/ecom/v1/fulfillments/orders/{order_id}/create-fulfillment",
                action=action,
                before_write=context.before_write,
                body={"fulfillment": fulfillment},
            )
            fid = data.get("fulfillmentId") if isinstance(data, dict) else None
            if not fid:
                raise ConnectorWriteError(
                    "Wix eCommerce did not confirm the fulfillment id.", response=data
                )
            return {"order_id": order_id, "fulfillment_id": str(fid)}
        fulfillment_id = wix_id(record["fulfillment_id"], "fulfillment_id")
        client.write(
            "PATCH",
            f"/ecom/v1/fulfillments/{fulfillment_id}/orders/{order_id}",
            action=action,
            before_write=context.before_write,
            body={"fulfillment": {"trackingInfo": tracking}},
        )
        return {"order_id": order_id, "fulfillment_id": fulfillment_id}

    @staticmethod
    def _write_coupon(
        client: WixClient,
        context: WriteContext,
        action: str,
        operation: str,
        record: dict[str, Any],
    ) -> dict[str, Any]:
        if operation == "delete":
            coupon_id = wix_id(record["id"], "id")
            client.write(
                "DELETE",
                f"/stores/v2/coupons/{coupon_id}",
                action=action,
                before_write=context.before_write,
            )
            return {"id": coupon_id, "deleted": True}
        if operation == "create":
            spec: dict[str, Any] = {
                "name": text_field(record, "name", required=True),
                "code": text_field(record, "code", required=True),
                "active": bool_val(record.get("active", True), "active"),
                "startTime": epoch_millis(
                    record.get("startTime") or int(time.time() * 1000), "startTime"
                ),
            }
            if record.get("percentOffRate") is not None:
                spec["percentOffRate"] = nonneg_number(record["percentOffRate"], "percentOffRate")
            elif record.get("moneyOffAmount") is not None:
                spec["moneyOffAmount"] = nonneg_number(record["moneyOffAmount"], "moneyOffAmount")
            elif record.get("freeShipping") is True:
                spec["freeShipping"] = True
            if record.get("expirationTime") is not None:
                spec["expirationTime"] = epoch_millis(record["expirationTime"], "expirationTime")
            if record.get("usageLimit") is not None:
                spec["usageLimit"] = nonneg_int(record["usageLimit"], "usageLimit")
            if record.get("limitedToOneItem") is not None:
                spec["limitedToOneItem"] = bool_val(record["limitedToOneItem"], "limitedToOneItem")
            if record.get("minimumSubtotal") is not None:
                spec["minimumSubtotal"] = nonneg_number(
                    record["minimumSubtotal"], "minimumSubtotal"
                )
            elif not spec.get("freeShipping"):
                # Wix takes a scope or a minimum subtotal, never both, and
                # refuses a scope on a free shipping coupon.
                spec["scope"] = {"namespace": "stores"}
            data = client.write(
                "POST",
                "/stores/v2/coupons",
                action=action,
                before_write=context.before_write,
                body={"specification": spec},
            )
            cid = data.get("id") if isinstance(data, dict) else None
            if not cid:
                raise ConnectorWriteError(
                    "Wix Stores did not confirm the coupon id.", response=data
                )
            return {"id": str(cid)}
        coupon_id = wix_id(record["id"], "id")
        patch: dict[str, Any] = {}
        if "name" in record:
            patch["name"] = text_field(record, "name", required=True)
        if "active" in record:
            patch["active"] = bool_val(record["active"], "active")
        if record.get("expirationTime") is not None:
            patch["expirationTime"] = epoch_millis(record["expirationTime"], "expirationTime")
        if record.get("usageLimit") is not None:
            patch["usageLimit"] = nonneg_int(record["usageLimit"], "usageLimit")
        if record.get("minimumSubtotal") is not None:
            patch["minimumSubtotal"] = nonneg_number(record["minimumSubtotal"], "minimumSubtotal")
        client.write(
            "PATCH",
            f"/stores/v2/coupons/{coupon_id}",
            action=action,
            before_write=context.before_write,
            body={"specification": patch},
        )
        return {"id": coupon_id}


register_writer(WixWriter())
