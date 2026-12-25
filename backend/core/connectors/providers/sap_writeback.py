"""SAP OData purchase-order creation with a same-session CSRF token."""

import httpx

from backend.core.connectors.sources.sap_s4hana import orders_url
from backend.core.connectors.writers import (
    ConnectorWriteError,
    WriteField,
    WriteRecordType,
    register_writer,
)
from backend.core.connectors.writers.connection import write_connection


class SapWriter:
    connector_type = "sap_s4hana"
    requires_dispatch_fence = True
    record_types = (
        WriteRecordType(
            "PurchaseOrder",
            ("create",),
            ("PurchaseOrder",),
            label="Purchase order",
            fields=(
                WriteField(
                    "order",
                    "SAP purchase order header and item payload.",
                    required_for=("create",),
                    kind="mapping",
                ),
            ),
        ),
    )

    def validate(self, record_type, operation, record):
        if set(record) != {"order"} or not isinstance(record["order"], dict) or not record["order"]:
            raise ConnectorWriteError("Provide a SAP purchase order body.")

    def receipt_key(self, *, record_type, operation, record, target_key, request_key):
        return request_key

    def account_identity(self, context):
        return orders_url(
            write_connection(context, self.connector_type, "sap_s4hana.PurchaseOrder.create").config
        )

    def write(self, context, *, record_type, operation, record, request_id):
        conn = write_connection(context, self.connector_type, "sap_s4hana.PurchaseOrder.create")
        url = orders_url(conn.config)
        token = conn.secrets.get("access_token")
        if not token:
            raise ConnectorWriteError(
                "Replace the SAP access token.", provider_details={"definitely_not_sent": True}
            )
        with httpx.Client(
            timeout=30,
            follow_redirects=False,
            headers={"Authorization": "Bearer " + token, "Accept": "application/json"},
        ) as client:
            try:
                challenge = client.get(url, params={"$top": 0}, headers={"X-CSRF-Token": "Fetch"})
                csrf = challenge.headers.get("x-csrf-token")
                if (
                    challenge.status_code != 200
                    or not csrf
                    or csrf.lower() in {"required", "fetch"}
                ):
                    raise ConnectorWriteError(
                        "SAP did not grant a write session.",
                        status_code=challenge.status_code,
                        provider_details={"definitely_not_sent": True},
                    )
                if context.before_write:
                    context.before_write()
                reply = client.post(
                    url,
                    headers={"X-CSRF-Token": csrf, "Prefer": "return=representation"},
                    json=record["order"],
                )
            except httpx.TransportError as exc:
                raise ConnectorWriteError(
                    f"SAP delivery was not confirmed ({type(exc).__name__})."
                ) from exc
        try:
            data = reply.json()
        except ValueError:
            data = None
        if reply.status_code != 201 or not isinstance(data, dict) or not data.get("PurchaseOrder"):
            raise ConnectorWriteError(
                "SAP did not confirm purchase order creation.",
                status_code=reply.status_code,
                response=data if data is not None else reply.text,
                provider_details={
                    "definitely_not_sent": reply.status_code in {400, 401, 403, 404, 422, 429}
                },
            )
        return data


register_writer(SapWriter())
