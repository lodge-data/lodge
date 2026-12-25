"""Read an Epicor Kinetic REST v2 BAQ into a governed, keyed table."""

from __future__ import annotations

import asyncio
import base64
import re
from urllib.parse import urlencode, urljoin, urlsplit

from backend.core.connectors.sources.manufacturing_api import (
    ManufacturingApiError,
    ManufacturingTableSource,
    ReadOnlyApi,
    https_endpoint,
    required_text,
    validate_row,
)
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import SECRET_MARKER, ConfigSpec


@SourceRegistry.register
class EpicorSource(ManufacturingTableSource):
    connector_type = "epicor"
    SCOPE_FIELDS = ["baq_url"]

    def __init__(self, credentials: dict, config: dict):
        super().__init__(credentials, config)
        endpoint = https_endpoint(required_text(config, "baq_url"))
        if not re.search(r"/api/v2/odata/[^/]+/BaqSvc/[^/]+/Data$", urlsplit(endpoint).path):
            raise ValueError("baq_url must be an Epicor REST v2 BAQ /Data endpoint")
        keys = config.get("primary_keys")
        if (
            not isinstance(keys, list)
            or not keys
            or any(
                not isinstance(k, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k)
                for k in keys
            )
            or len(set(keys)) != len(keys)
        ):
            raise ValueError("primary_keys must contain unique BAQ result column names")
        self._keys = keys
        self.page_size = config.get("page_size", 500)
        if type(self.page_size) is not int or not 1 <= self.page_size <= 1000:
            raise ValueError("page_size must be an integer between 1 and 1000")
        mode = config.get("authentication", "basic")
        if mode == "basic":
            username = required_text(credentials, "username")
            if ":" in username:
                raise ValueError("username cannot contain a colon")
            password = required_text(credentials, "password")
            auth = "Basic " + base64.b64encode(f"{username}:{password}".encode()).decode()
        elif mode == "bearer":
            auth = "Bearer " + required_text(credentials, "bearer_token")
        else:
            raise ValueError("authentication must be basic or bearer")
        self.api = ReadOnlyApi(
            endpoint,
            {
                "Authorization": auth,
                "X-API-Key": required_text(credentials, "api_key"),
            },
        )
        self.stream_names = ["baq"]

    def keys(self, name: str) -> list[str]:
        return self._keys

    def source_path(self, name: str) -> str:
        return self.api.endpoint

    def page_url(self, skip: int, *, size: int | None = None) -> str:
        return (
            self.api.endpoint
            + "?"
            + urlencode(
                {
                    "$top": self.page_size if size is None else size,
                    "$skip": skip,
                    "$orderby": ",".join(self._keys),
                }
            )
        )

    def check_connection(self) -> tuple[bool, str | None]:
        try:
            rows = self._page(self.api.get(self.page_url(0, size=1)))
            for row in rows:
                validate_row(row, self._keys)
            return True, None
        except (ManufacturingApiError, ValueError) as exc:
            return False, str(exc)

    @staticmethod
    def _page(payload):
        if not isinstance(payload, dict) or not isinstance(payload.get("value"), list):
            raise ManufacturingApiError("Epicor response must contain an OData value array")
        return payload["value"]

    async def records(self, name: str):
        skip = 0
        url = self.page_url(skip)
        seen_keys: set[tuple] = set()
        seen_urls: set[str] = set()
        for _ in range(100_000):
            if url in seen_urls:
                raise ManufacturingApiError("Epicor repeated a pagination URL; sync is incomplete")
            seen_urls.add(url)
            payload = await asyncio.to_thread(self.api.get, url)
            rows = self._page(payload)
            if not rows:
                if payload.get("@odata.nextLink"):
                    raise ManufacturingApiError("Epicor returned an empty page with a continuation")
                return
            for row in rows:
                validate_row(row, self._keys)
            identities = [tuple(row[key] for key in self._keys) for row in rows]
            for identity in identities:
                if identity in seen_keys:
                    raise ManufacturingApiError(
                        "Epicor repeated a primary key; use unique keys and stable BAQ results"
                    )
                seen_keys.add(identity)
            for row in rows:
                yield row
            skip += len(rows)
            next_link = payload.get("@odata.nextLink")
            if next_link is not None:
                if not isinstance(next_link, str) or not next_link:
                    raise ManufacturingApiError("Epicor continuation must be a non-empty URL")
                url = urljoin(url, next_link)
                # ReadOnlyApi authorizes the exact endpoint, including company and BAQ.
            else:
                # Some servers cap $top below the requested size. Only an empty
                # page ends offset paging; a short page must not truncate a feed.
                url = self.page_url(skip)
        raise ManufacturingApiError("Epicor exceeded the page safety limit; sync is incomplete")

    @classmethod
    def predict_table_names(cls, config: dict) -> list[str]:
        return ["Epicor Kinetic baq"] + (
            ["Epicor Kinetic events"] if config.get("webhook_enabled") else []
        )

    @classmethod
    def spec(cls) -> ConfigSpec:
        secret = {"type": "string", "format": "password", SECRET_MARKER: True}
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name="Epicor Kinetic",
            documentation_url="https://www.epicor.com/en-us/products/enterprise-resource-planning-erp/kinetic/tools-and-technology/open-rest-api/",
            config_schema={
                "type": "object",
                "required": ["baq_url", "primary_keys"],
                "properties": {
                    "webhook_enabled": {
                        "type": "boolean",
                        "default": False,
                        "title": "Receive signed events",
                        "description": "Save signed events in a separate events table.",
                    },
                    "baq_url": {
                        "type": "string",
                        "format": "uri",
                        "title": "BAQ data URL",
                        "description": (
                            "Public HTTPS REST v2 endpoint ending "
                            "/api/v2/odata/{company}/BaqSvc/{query}/Data. "
                            "Use a read-only BAQ without required parameters."
                        ),
                    },
                    "primary_keys": {
                        "type": "array",
                        "items": {"type": "string"},
                        "title": "Unique key columns",
                        "description": (
                            "Exact result column names; together they must "
                            "uniquely identify each row."
                        ),
                    },
                    "authentication": {
                        "type": "string",
                        "enum": ["basic", "bearer"],
                        "default": "basic",
                    },
                    "page_size": {"type": "integer", "default": 500, "minimum": 1, "maximum": 1000},
                },
            },
            credentials_schema={
                "type": "object",
                "required": ["api_key"],
                "properties": {
                    "webhook_signing_secret": {
                        "type": "string",
                        "format": "password",
                        SECRET_MARKER: True,
                        "title": "Webhook signing secret (hex)",
                    },
                    "api_key": {**secret, "title": "API key"},
                    "username": {"type": "string", "title": "Username (basic authentication)"},
                    "password": {**secret, "title": "Password (basic authentication)"},
                    "bearer_token": {**secret, "title": "Access token (bearer authentication)"},
                },
            },
            features={
                "supports_incremental": False,
                "trigger_modes": ["scheduled", "manual", "webhook"],
                "supports_webhooks": True,
                "default_sync_interval_minutes": 5,
                "minimum_sync_interval_minutes": 1,
            },
        )
