"""NetSuite purchase orders from an account-specific SuiteTalk REST endpoint."""

import asyncio
import re

from backend.core.connectors.sources.manufacturing_api import (
    ManufacturingApiError,
    ManufacturingTableSource,
    ReadOnlyApi,
    required_text,
)
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import SECRET_MARKER, ConfigSpec


def purchase_orders_url(config):
    account = required_text(config, "account").lower().replace("_", "-")
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", account):
        raise ValueError("Enter the NetSuite account ID, including any sandbox suffix.")
    return f"https://{account}.suitetalk.api.netsuite.com/services/rest/record/v1/purchaseOrder"


@SourceRegistry.register
class NetSuiteSource(ManufacturingTableSource):
    connector_type = "netsuite"
    stream_names = ["purchase orders"]
    SCOPE_FIELDS = ["account"]

    def __init__(self, credentials, config):
        super().__init__(credentials, config)
        self.api = ReadOnlyApi(
            purchase_orders_url(config),
            {"Authorization": "Bearer " + required_text(credentials, "access_token")},
            subtree=True,
        )

    def keys(self, name):
        return ["id"]

    def source_path(self, name):
        return self.api.endpoint

    def _index(self, offset, limit):
        data = self.api.get(f"{self.api.endpoint}?limit={limit}&offset={offset}")
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("items"), list)
            or type(data.get("hasMore")) is not bool
            or data.get("offset") != offset
            or (data["hasMore"] and len(data["items"]) != limit)
        ):
            raise ManufacturingApiError("Invalid NetSuite purchase order index.")
        return data

    def check_connection(self):
        try:
            self._index(0, 1)
            return True, None
        except ManufacturingApiError as exc:
            return False, str(exc)

    async def records(self, name):
        offset = 0
        seen = set()
        while True:
            page = await asyncio.to_thread(self._index, offset, 100)
            for item in page["items"]:
                key = item.get("id") if isinstance(item, dict) else None
                if not isinstance(key, str) or not re.fullmatch(r"[0-9]+", key) or key in seen:
                    raise ManufacturingApiError("Invalid or repeated NetSuite purchase order ID.")
                seen.add(key)
                row = await asyncio.to_thread(
                    self.api.get, f"{self.api.endpoint}/{key}?expandSubResources=true"
                )
                if not isinstance(row, dict) or row.get("id") != key:
                    raise ManufacturingApiError("NetSuite returned a different purchase order.")
                for value in row.values():
                    if isinstance(value, dict) and value.get("hasMore") is True:
                        raise ManufacturingApiError(
                            "NetSuite returned a partial purchase order sublist."
                        )
                yield row
            if not page["hasMore"]:
                break
            offset += len(page["items"])

    @classmethod
    def predict_table_names(cls, config):
        return ["NetSuite purchase orders"]

    @classmethod
    def spec(cls):
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name="NetSuite",
            documentation_url="https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/article_161165602348.html",
            config_schema={
                "type": "object",
                "required": ["account"],
                "properties": {
                    "account": {
                        "type": "string",
                        "title": "NetSuite account ID",
                        "description": "Company account ID, including any sandbox suffix.",
                    }
                },
            },
            credentials_schema={
                "type": "object",
                "required": ["access_token"],
                "properties": {
                    "access_token": {
                        "type": "string",
                        "title": "SuiteTalk OAuth bearer token",
                        "description": "REST web services token. Replace it when it expires.",
                        SECRET_MARKER: True,
                    }
                },
            },
            features={"supports_incremental": False, "trigger_modes": ["manual", "scheduled"]},
        )
