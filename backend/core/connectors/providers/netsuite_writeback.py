"""SuiteTalk purchase order creation and memo edits."""

import re

from backend.core.connectors.sources.netsuite import purchase_orders_url
from backend.core.connectors.writers import (
    ConnectorWriteError,
    WriteField,
    WriteRecordType,
    register_writer,
)
from backend.core.connectors.writers.connection import write_connection
from backend.core.connectors.writers.http import provider_error
from backend.core.connectors.writers.tenant_http import tenant_request


class NetSuiteWriter:
    connector_type = "netsuite"
    requires_dispatch_fence = True
    record_types = (
        WriteRecordType(
            "PurchaseOrder",
            ("create", "update"),
            ("id",),
            label="Purchase order",
            fields=(
                WriteField(
                    "order",
                    "SuiteTalk purchase order body, including vendor and lines.",
                    kind="mapping",
                    required_for=("create",),
                    operations=("create",),
                ),
                WriteField(
                    "id",
                    "Internal purchase order ID.",
                    required_for=("update",),
                    operations=("update",),
                ),
                WriteField(
                    "memo", "Replacement memo.", required_for=("update",), operations=("update",)
                ),
            ),
        ),
    )

    def validate(self, record_type, operation, record):
        if operation == "create":
            order = record.get("order")
            if (
                set(record) != {"order"}
                or not isinstance(order, dict)
                or not isinstance(order.get("entity"), dict)
                or not order["entity"].get("id")
            ):
                raise ConnectorWriteError("Provide the purchase order with its vendor entity ID.")
        elif (
            set(record) != {"id", "memo"}
            or not isinstance(record["memo"], str)
            or not re.fullmatch(r"[0-9]+", str(record["id"]))
        ):
            raise ConnectorWriteError(
                "Updating the memo requires a numeric purchase order ID and memo text."
            )

    def receipt_key(self, *, record_type, operation, record, target_key, request_key):
        return request_key

    def account_identity(self, context):
        return purchase_orders_url(write_connection(context, "netsuite", context.action).config)

    def write(self, context, *, record_type, operation, record, request_id):
        conn = write_connection(context, "netsuite", f"netsuite.PurchaseOrder.{operation}")
        base = purchase_orders_url(conn.config)
        token = conn.secrets.get("access_token")
        if not token:
            raise ConnectorWriteError(
                "Replace the SuiteTalk access token.",
                provider_details={"definitely_not_sent": True},
            )
        create = operation == "create"
        response = tenant_request(
            "NetSuite",
            "POST" if create else "PATCH",
            base if create else f"{base}/{record['id']}",
            token=token,
            json_body=record["order"] if create else {"memo": record["memo"]},
            before_send=context.before_write,
        )
        if response.status_code == 204:
            if not create:
                return {"id": str(record["id"])}
            location = response.headers.get("location", "")
            match = re.fullmatch(re.escape(base) + r"/([0-9]+)", location, re.IGNORECASE)
            if match:
                return {"id": match.group(1)}
        raise provider_error(
            "NetSuite",
            response,
            "NetSuite did not confirm the purchase order change.",
            references={
                "definitely_not_sent": response.status_code in {400, 401, 403, 404, 422, 429}
            },
        )


register_writer(NetSuiteWriter())
