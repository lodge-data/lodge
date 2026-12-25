"""Oracle Fusion Cloud Procurement purchase requisition headers."""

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


def requisitions_url(config: dict) -> str:
    host = required_text(config, "hostname").lower()
    if not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+oraclecloud\.com", host):
        raise ValueError("Enter the Fusion application hostname ending in .oraclecloud.com.")
    return f"https://{host}/fscmRestApi/resources/11.13.18.05/purchaseRequisitions"


@SourceRegistry.register
class OracleFusionSource(ManufacturingTableSource):
    connector_type = "oracle_fusion"
    stream_names = ["purchase requisitions"]
    SCOPE_FIELDS = ["hostname"]

    def __init__(self, credentials, config):
        super().__init__(credentials, config)
        self.api = ReadOnlyApi(
            requisitions_url(config),
            {"Authorization": "Bearer " + required_text(credentials, "access_token")},
        )

    def keys(self, name):
        return ["RequisitionHeaderId"]

    def source_path(self, name):
        return self.api.endpoint

    def _page(self, after, limit):
        url = f"{self.api.endpoint}?limit={limit}&orderBy=RequisitionHeaderId:asc"
        if after:
            url += f"&q=RequisitionHeaderId%3E{after}"
        data = self.api.get(url)
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("items"), list)
            or type(data.get("hasMore")) is not bool
        ):
            raise ManufacturingApiError("Oracle returned an invalid requisitions page.")
        if data["hasMore"] and not data["items"]:
            raise ManufacturingApiError(
                "Oracle reported more requisitions without returning a row."
            )
        for row in data["items"]:
            key = row.get("RequisitionHeaderId") if isinstance(row, dict) else None
            if type(key) is not int or key <= after:
                raise ManufacturingApiError(
                    "Oracle returned an invalid or repeated requisition ID."
                )
            after = key
        return data

    def check_connection(self):
        try:
            self._page(0, 1)
            return True, None
        except ManufacturingApiError as exc:
            return False, str(exc)

    async def records(self, name):
        after = 0
        while True:
            page = await asyncio.to_thread(self._page, after, 100)
            for row in page["items"]:
                yield row
                after = row["RequisitionHeaderId"]
            if not page["hasMore"]:
                return

    @classmethod
    def predict_table_names(cls, config):
        return ["Oracle Fusion Cloud ERP purchase requisitions"]

    @classmethod
    def spec(cls):
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name="Oracle Fusion Cloud ERP",
            documentation_url="https://docs.oracle.com/en/cloud/saas/procurement/26d/fapra/api-purchase-requisitions.html",
            config_schema={
                "type": "object",
                "required": ["hostname"],
                "properties": {
                    "hostname": {
                        "type": "string",
                        "title": "Fusion application hostname",
                        "description": "Oracle Cloud application host for this environment.",
                    }
                },
            },
            credentials_schema={
                "type": "object",
                "required": ["access_token"],
                "properties": {
                    "access_token": {
                        "type": "string",
                        "title": "OAuth bearer token",
                        "description": "Procurement REST token. Replace it when it expires.",
                        SECRET_MARKER: True,
                    }
                },
            },
            features={"supports_incremental": False, "trigger_modes": ["manual", "scheduled"]},
        )
