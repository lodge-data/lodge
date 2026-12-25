"""SAP S/4HANA Cloud purchase order headers through OData V4."""

import asyncio
import re
from urllib.parse import urljoin

from backend.core.connectors.sources.manufacturing_api import (
    ManufacturingApiError,
    ManufacturingTableSource,
    ReadOnlyApi,
    required_text,
)
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import SECRET_MARKER, ConfigSpec


def orders_url(config):
    name = required_text(config, "system")
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name):
        raise ValueError("Provide the S/4HANA Cloud API system name.")
    return (
        f"https://{name}.s4hana.cloud.sap/sap/opu/odata4/sap/"
        "api_purchaseorder_2/srvd_a2x/sap/purchaseorder/0001/PurchaseOrder"
    )


@SourceRegistry.register
class SapS4hanaSource(ManufacturingTableSource):
    connector_type = "sap_s4hana"
    stream_names = ["purchase orders"]
    SCOPE_FIELDS = ["system"]

    def __init__(self, credentials, config):
        super().__init__(credentials, config)
        self.api = ReadOnlyApi(
            orders_url(config),
            {"Authorization": "Bearer " + required_text(credentials, "access_token")},
        )

    def keys(self, name):
        return ["PurchaseOrder"]

    def source_path(self, name):
        return self.api.endpoint

    def _page(self, url):
        result = self.api.get(url)
        if not isinstance(result, dict) or not isinstance(result.get("value"), list):
            raise ManufacturingApiError("Invalid SAP purchase order collection response.")
        return result

    def check_connection(self):
        try:
            self._page(self.api.endpoint + "?$top=1")
            return True, None
        except ManufacturingApiError as exc:
            return False, str(exc)

    async def records(self, name):
        url = self.api.endpoint
        visited = set()
        while url:
            if url in visited:
                raise ManufacturingApiError("SAP returned a repeated continuation link.")
            visited.add(url)
            page = await asyncio.to_thread(self._page, url)
            for order in page["value"]:
                yield order
            next_link = page.get("@odata.nextLink")
            url = urljoin(url, next_link) if next_link else None

    @classmethod
    def predict_table_names(cls, config):
        return ["SAP S/4HANA Cloud purchase orders"]

    @classmethod
    def spec(cls):
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name="SAP S/4HANA Cloud",
            documentation_url="https://api.sap.com/api/CE_PURCHASEORDER_0001/overview",
            config_schema={
                "type": "object",
                "required": ["system"],
                "properties": {
                    "system": {
                        "type": "string",
                        "title": "API system name",
                        "description": "Hostname label before .s4hana.cloud.sap.",
                    }
                },
            },
            credentials_schema={
                "type": "object",
                "required": ["access_token"],
                "properties": {
                    "access_token": {
                        "type": "string",
                        "title": "Procurement API bearer token",
                        "format": "password",
                        SECRET_MARKER: True,
                    }
                },
            },
            features={"supports_incremental": False, "trigger_modes": ["manual", "scheduled"]},
        )
