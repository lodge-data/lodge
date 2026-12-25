"""Prefix-scoped object creation and version-conditional content replacement."""

import base64
import re
from contextlib import closing

from backend.core.connectors.sources.azure_blob import AzureBlobSource
from backend.core.connectors.sources.s3 import S3Source
from backend.core.connectors.writers import (
    ConnectorWriteError,
    WriteField,
    WriteRecordType,
    register_writer,
)
from backend.core.connectors.writers.connection import write_connection


class ObjectWriter:
    requires_dispatch_fence = True
    record_types = (
        WriteRecordType(
            "Object",
            ("create", "update"),
            ("key", "etag"),
            fields=(
                WriteField(
                    "key",
                    "Complete object name inside the configured prefix.",
                    required_for=("create", "update"),
                ),
                WriteField("text", "UTF-8 file content. Supply text or Base64."),
                WriteField("base64", "Base64-encoded file content."),
                WriteField(
                    "etag",
                    "Previously observed ETag, exactly as returned.",
                    required_for=("update",),
                    operations=("update",),
                ),
            ),
        ),
    )

    def __init__(self, provider):
        self.connector_type = provider

    def validate(self, record_type, operation, record):
        fields = {"key", "text", "base64"} | ({"etag"} if operation == "update" else set())
        key = record.get("key")
        if (
            set(record) - fields
            or not isinstance(key, str)
            or not key
            or any(p in (".", "..", "") for p in key.split("/"))
            or any(ord(c) < 32 for c in key)
        ):
            raise ConnectorWriteError("Provide a valid object key and content.")
        if operation == "update":
            etag = record.get("etag")
            pattern = (
                r'"[^"\x00-\x1f\x7f]+"'
                if self.connector_type == "s3"
                else r'(?:0x[0-9a-fA-F]+|"[^"\x00-\x1f\x7f]+")'
            )
            if not isinstance(etag, str) or not re.fullmatch(pattern, etag):
                raise ConnectorWriteError("Provide the exact reviewed ETag for replacement.")
        if ("text" in record) == ("base64" in record):
            raise ConnectorWriteError("Provide exactly one of text or Base64.")
        self._bytes(record)

    @staticmethod
    def _bytes(record):
        try:
            if "text" in record and isinstance(record["text"], str):
                return record["text"].encode()
            return base64.b64decode(record["base64"], validate=True)
        except (KeyError, TypeError, ValueError) as exc:
            raise ConnectorWriteError("Invalid object content encoding.") from exc

    def receipt_key(self, *, record_type, operation, record, target_key, request_key):
        return request_key

    def account_identity(self, context):
        config = write_connection(context, self.connector_type, context.action).config
        return repr(
            (
                self.connector_type,
                config.get("account_url"),
                config.get("bucket"),
                config.get("container"),
                config.get("prefix"),
            )
        )

    def write(self, context, *, record_type, operation, record, request_id):
        from azure.core import MatchConditions
        from azure.core.exceptions import AzureError
        from botocore.exceptions import BotoCoreError, ClientError

        conn = write_connection(
            context, self.connector_type, f"{self.connector_type}.Object.{operation}"
        )
        key = record["key"]
        prefix = (conn.config.get("prefix") or "").lstrip("/")
        if conn.config.get("allow_object_writes") is not True or not key.startswith(prefix):
            raise ConnectorWriteError(
                "Enable object writes and select a key under the connection prefix.",
                provider_details={"definitely_not_sent": True},
            )
        body = self._bytes(record)
        create = operation == "create"
        try:
            if self.connector_type == "s3":
                provider = S3Source(conn.secrets, conn.config).provider
                with closing(provider.build_client_sync()) as client:
                    if context.before_write:
                        context.before_write()
                    result = client.put_object(
                        Bucket=conn.config["bucket"],
                        Key=key,
                        Body=body,
                        **({"IfNoneMatch": "*"} if create else {"IfMatch": record["etag"]}),
                    )
                    etag = result["ETag"]
            else:
                provider = AzureBlobSource(conn.secrets, conn.config).provider
                with closing(provider.build_container_client_sync()) as client:
                    if context.before_write:
                        context.before_write()
                    result = client.upload_blob(
                        name=key,
                        data=body,
                        overwrite=not create,
                        **(
                            {}
                            if create
                            else {
                                "etag": record["etag"],
                                "match_condition": MatchConditions.IfNotModified,
                            }
                        ),
                    )
                    etag = result["etag"]
        except (KeyError, OSError, AzureError, BotoCoreError, ClientError) as exc:
            raise ConnectorWriteError(
                f"Storage did not confirm the write ({type(exc).__name__})."
            ) from exc
        return {"key": key, "etag": etag}


for _provider in ("s3", "azure_blob"):
    register_writer(ObjectWriter(_provider))
