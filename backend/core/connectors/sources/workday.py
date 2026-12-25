"""Non-effective-dated single-instance Workday custom objects."""

import asyncio
import re
from urllib.parse import quote

from backend.core.connectors.sources.manufacturing_api import (
    ManufacturingApiError,
    ManufacturingTableSource,
    ReadOnlyApi,
    required_text,
)
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import SECRET_MARKER, ConfigSpec


def object_base(config):
    host = required_text(config, "hostname").lower()
    if not re.fullmatch(
        r"(?:[a-z0-9-]+\.)+(?:myworkday\.com|workday\.com|workdayservices\.com)", host
    ):
        raise ValueError("Enter the Workday tenant API hostname.")
    tenant, alias = (required_text(config, k) for k in ("tenant", "alias"))
    if not all(re.fullmatch(r"[A-Za-z0-9_-]+", s) for s in (tenant, alias)):
        raise ValueError("Invalid Workday tenant or custom object alias.")
    return f"https://{host}/api/customObject/v2/{tenant}/customObjects/{alias}"


def parent_path(value):
    if (
        not isinstance(value, str)
        or not value
        or value in (".", "..")
        or any(ord(c) < 32 or c in "/\\?#%" for c in value)
    ):
        raise ValueError("Provide a Workday ID or typed reference ID.")
    return quote(value, safe="=")


@SourceRegistry.register
class WorkdaySource(ManufacturingTableSource):
    connector_type = "workday"
    SCOPE_FIELDS = ["hostname", "tenant", "alias", "parent_ids"]

    def __init__(self, credentials, config):
        super().__init__(credentials, config)
        self.api = ReadOnlyApi(
            object_base(config),
            {"Authorization": "Bearer " + required_text(credentials, "access_token")},
            subtree=True,
        )
        parents = config.get("parent_ids")
        if not isinstance(parents, list) or not parents:
            raise ValueError("Select at least one Workday business object ID.")
        self.parents = list(dict.fromkeys(parent_path(p) for p in parents))
        self.stream_names = [config["alias"]]

    def keys(self, name):
        return ["id"]

    def source_path(self, name):
        return self.api.endpoint

    def _get(self, parent):
        row = self.api.get(f"{self.api.endpoint}/{parent}")
        if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"]:
            raise ManufacturingApiError("Workday returned an invalid custom object.")
        return row

    def check_connection(self):
        try:
            self._get(self.parents[0])
            return True, None
        except ManufacturingApiError as exc:
            return False, str(exc)

    async def records(self, name):
        for parent in self.parents:
            yield await asyncio.to_thread(self._get, parent)

    @classmethod
    def predict_table_names(cls, config):
        return ["Workday " + config["alias"]] if config.get("alias") else []

    @classmethod
    def spec(cls):
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name="Workday",
            documentation_url="https://developer.workday.com/documentation/vjs1621308998420/CustomObjectSingleInstanceRESTAPIs",
            config_schema={
                "type": "object",
                "required": cls.SCOPE_FIELDS,
                "properties": {
                    "hostname": {"type": "string", "title": "Tenant API hostname"},
                    "tenant": {"type": "string", "title": "Tenant name"},
                    "alias": {
                        "type": "string",
                        "title": "Single-instance custom object web service alias",
                    },
                    "parent_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                        "title": "Business object IDs or typed reference IDs",
                    },
                },
            },
            credentials_schema={
                "type": "object",
                "required": ["access_token"],
                "properties": {
                    "access_token": {
                        "type": "string",
                        "title": "Workday API access token",
                        "format": "password",
                        SECRET_MARKER: True,
                    }
                },
            },
            features={"supports_incremental": False, "trigger_modes": ["manual", "scheduled"]},
        )
