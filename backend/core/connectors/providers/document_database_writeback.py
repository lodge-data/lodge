"""Insert one item without replacing another item with the same key."""

import base64
from binascii import Error as Base64Error

from backend.core.connectors.providers.document_databases import (
    LABELS,
    collection_client,
    location,
    wire_values,
)
from backend.core.connectors.writers import (
    ConnectorWriteError,
    WriteField,
    WriteRecordType,
    register_writer,
)
from backend.core.connectors.writers.connection import write_connection


def attribute(value):
    if not isinstance(value, dict) or len(value) != 1:
        raise ValueError("Use a DynamoDB AttributeValue object for each attribute.")
    kind, data = next(iter(value.items()))
    if kind == "B":
        return {"B": base64.b64decode(data, validate=True)}
    if kind == "BS":
        return {"BS": [base64.b64decode(item, validate=True) for item in data]}
    if kind == "L":
        return {"L": [attribute(item) for item in data]}
    if kind == "M":
        return {"M": {k: attribute(v) for k, v in data.items()}}
    if kind not in {"N", "S", "BOOL", "NULL", "NS", "SS"}:
        raise ValueError("Unknown DynamoDB attribute type.")
    return value


class DocumentDatabaseWriter:
    requires_dispatch_fence = True

    def __init__(self, provider):
        self.connector_type = provider
        self.record_types = (
            WriteRecordType(
                "Item",
                ("create",),
                ("id",),
                fields=(
                    WriteField(
                        "document",
                        "Complete Cosmos document."
                        if provider == "cosmos_db"
                        else "Item attributes in DynamoDB JSON format.",
                        required_for=("create",),
                        kind="mapping",
                    ),
                ),
            ),
        )

    def validate(self, record_type, operation, record):
        doc = record.get("document")
        if set(record) != {"document"} or not isinstance(doc, dict) or not doc:
            raise ConnectorWriteError("Provide one nonempty document.")
        if self.connector_type == "cosmos_db":
            if not isinstance(doc.get("id"), str) or not doc["id"]:
                raise ConnectorWriteError("A Cosmos DB item needs a string ID.")
        else:
            try:
                for value in doc.values():
                    attribute(value)
            except (AttributeError, TypeError, ValueError, Base64Error) as exc:
                raise ConnectorWriteError("Provide valid DynamoDB attribute values.") from exc

    def receipt_key(self, *, record_type, operation, record, target_key, request_key):
        return request_key

    def _connection(self, context):
        return write_connection(context, self.connector_type, f"{self.connector_type}.Item.create")

    def account_identity(self, context):
        conn = self._connection(context)
        # The same region and table name may occur in many AWS accounts.
        if self.connector_type == "dynamodb":
            with collection_client(self.connector_type, conn.config, conn.secrets) as client:
                return client.describe_table(TableName=conn.config["collection"])["Table"][
                    "TableArn"
                ]
        return repr((self.connector_type, *location(self.connector_type, conn.config)))

    def write(self, context, *, record_type, operation, record, request_id):
        conn = self._connection(context)
        doc = record["document"]
        with collection_client(self.connector_type, conn.config, conn.secrets) as client:
            if self.connector_type == "cosmos_db":
                if context.before_write:
                    context.before_write()
                try:
                    result = client.create_item(body=doc)
                except Exception as exc:
                    raise ConnectorWriteError(
                        f"Cosmos DB did not confirm creation ({type(exc).__name__})."
                    ) from exc
                if result.get("id") != doc["id"]:
                    raise ConnectorWriteError("Cosmos DB returned an unexpected item ID.")
                return {"id": result["id"], "etag": result.get("_etag")}
            table = conn.config["collection"]
            schema = client.describe_table(TableName=table)["Table"]["KeySchema"]
            partition = next(key["AttributeName"] for key in schema if key["KeyType"] == "HASH")
            item = {k: attribute(v) for k, v in doc.items()}
            if any(k["AttributeName"] not in item for k in schema):
                raise ConnectorWriteError(
                    "The item must include the full table key.",
                    provider_details={"definitely_not_sent": True},
                )
            if context.before_write:
                context.before_write()
            try:
                client.put_item(
                    TableName=table,
                    Item=item,
                    ConditionExpression="attribute_not_exists(#pk)",
                    ExpressionAttributeNames={"#pk": partition},
                )
            except Exception as exc:
                raise ConnectorWriteError(
                    f"DynamoDB did not confirm creation ({type(exc).__name__})."
                ) from exc
            return {
                "id": wire_values({k["AttributeName"]: item[k["AttributeName"]] for k in schema})
            }


for _provider in LABELS:
    register_writer(DocumentDatabaseWriter(_provider))
