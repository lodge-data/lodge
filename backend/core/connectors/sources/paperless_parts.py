"""Paperless Parts sent quotes and orders, using the published v1 OpenAPI."""

from __future__ import annotations

import asyncio
import json
from urllib.parse import urlencode

from backend.core.connectors.sources.manufacturing_api import (
    ManufacturingApiError,
    ManufacturingTableSource,
    ReadOnlyApi,
    required_text,
)
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import SECRET_MARKER, ConfigSpec

API_URL = "https://api.paperlessparts.com/v1"


@SourceRegistry.register
class PaperlessPartsSource(ManufacturingTableSource):
    connector_type = "paperless_parts"
    SCOPE_FIELDS = ["streams"]

    def __init__(self, credentials: dict, config: dict):
        super().__init__(credentials, config)
        streams = config.get("streams", ["orders", "quotes"])
        if (
            not isinstance(streams, list)
            or not streams
            or any(item not in ("orders", "quotes") for item in streams)
        ):
            raise ValueError("streams must select orders, quotes, or both")
        self.stream_names = list(dict.fromkeys(streams))
        self.api = ReadOnlyApi(
            API_URL,
            {
                "Authorization": "API-Token " + required_text(credentials, "api_token"),
            },
            subtree=True,
        )

    def keys(self, name: str) -> list[str]:
        return ["number"] if name == "orders" else ["_lodge_quote_key"]

    def source_path(self, name: str) -> str:
        return f"{API_URL}/{name}/public"

    def _index(self, name: str):
        payload = self.api.get(f"{self.source_path(name)}/new")
        if not isinstance(payload, list):
            raise ManufacturingApiError("Paperless Parts index must be an array")
        return payload

    def check_connection(self) -> tuple[bool, str | None]:
        try:
            for name in self.stream_names:
                for item in self._index(name):
                    self._identity(name, item)
            return True, None
        except ManufacturingApiError as exc:
            return False, str(exc)

    @staticmethod
    def _identity(name: str, item) -> tuple[int, int | None]:
        if name == "orders":
            number, revision = item, None
        elif isinstance(item, dict):
            number, revision = item.get("quote"), item.get("revision_number")
        else:
            raise ManufacturingApiError("Paperless Parts quote index entry must be an object")
        if (
            type(number) is not int
            or number < 1
            or (revision is not None and (type(revision) is not int or revision < 0))
        ):
            raise ManufacturingApiError("Paperless Parts index has an invalid number or revision")
        return number, revision

    async def records(self, name: str):
        index = await asyncio.to_thread(self._index, name)
        seen: set[tuple[int, int | None]] = set()
        for item in index:
            number, revision = self._identity(name, item)
            if (number, revision) in seen:
                raise ManufacturingApiError("Paperless Parts repeated an index entry")
            seen.add((number, revision))
            url = f"{self.source_path(name)}/{number}"
            if revision is not None:
                url += "?" + urlencode({"revision": revision})
            record = await asyncio.to_thread(self.api.get, url)
            if not isinstance(record, dict) or record.get("number") != number:
                raise ManufacturingApiError(
                    "Paperless Parts detail does not match its requested number"
                )
            if name == "quotes" and record.get("revision_number") != revision:
                raise ManufacturingApiError(
                    "Paperless Parts detail does not match its requested revision"
                )
            if name == "quotes":
                if "_lodge_quote_key" in record:
                    raise ManufacturingApiError("API field collides with _lodge_quote_key")
                record = {**record, "_lodge_quote_key": json.dumps([number, revision])}
            yield record

    @classmethod
    def predict_table_names(cls, config: dict) -> list[str]:
        return [
            f"Paperless Parts {name}" for name in config.get("streams", ["orders", "quotes"])
        ] + (["Paperless Parts events"] if config.get("webhook_enabled") else [])

    @classmethod
    def spec(cls) -> ConfigSpec:
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name="Paperless Parts",
            documentation_url="https://docs.paperlessparts.com/",
            config_schema={
                "type": "object",
                "properties": {
                    "webhook_enabled": {
                        "type": "boolean",
                        "default": False,
                        "title": "Receive signed events",
                        "description": "Save signed events in a separate events table.",
                    },
                    "streams": {
                        "type": "array",
                        "title": "Records",
                        "default": ["orders", "quotes"],
                        "items": {"type": "string", "enum": ["orders", "quotes"]},
                        "description": (
                            "Complete order and sent-quote details, including nested items. "
                            "Each sync rereads details to capture edits."
                        ),
                    },
                },
            },
            credentials_schema={
                "type": "object",
                "required": ["api_token"],
                "properties": {
                    "webhook_signing_secret": {
                        "type": "string",
                        "format": "password",
                        SECRET_MARKER: True,
                        "title": "Webhook signing secret (hex)",
                    },
                    "api_token": {
                        "type": "string",
                        "format": "password",
                        "title": "API token",
                        SECRET_MARKER: True,
                    },
                },
            },
            features={
                "supports_incremental": False,
                "trigger_modes": ["scheduled", "manual", "webhook"],
                "supports_webhooks": True,
                "default_sync_interval_minutes": 60,
                "minimum_sync_interval_minutes": 5,
            },
        )
