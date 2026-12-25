"""Salesforce cases and ServiceNow incidents from the configured tenant."""

import asyncio
import re
from urllib.parse import urlencode

from backend.core.connectors.sources.manufacturing_api import (
    ManufacturingApiError,
    ManufacturingTableSource,
    ReadOnlyApi,
    required_text,
)
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import SECRET_MARKER, ConfigSpec


class ServiceRecordSource(ManufacturingTableSource):
    SCOPE_FIELDS = ["hostname"]

    def __init__(self, credentials, config):
        super().__init__(credentials, config)
        host = required_text(config, "hostname").lower()
        if not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)*", host) or not host.endswith(self.suffix):
            raise ValueError(f"Use a tenant hostname ending in {self.suffix}.")
        self.base = "https://" + host
        self.api = ReadOnlyApi(
            self.base + self.resource,
            {"Authorization": "Bearer " + required_text(credentials, "access_token")},
            subtree=True,
        )

    def keys(self, name):
        return [self.key]

    def source_path(self, name):
        return self.base + self.write_path

    @classmethod
    def predict_table_names(cls, config):
        return [cls.label + " " + cls.stream_names[0]]

    def check_connection(self):
        try:
            self.page(None, 1)
            return True, None
        except ManufacturingApiError as exc:
            return False, str(exc)

    async def records(self, name):
        cursor = None
        seen = set()
        while True:
            rows, cursor = await asyncio.to_thread(self.page, cursor, 200)
            for row in rows:
                if not isinstance(row, dict) or not row.get(self.key):
                    raise ManufacturingApiError("Provider returned a record without its ID.")
                yield row
            if cursor is None:
                break
            if cursor in seen:
                raise ManufacturingApiError("Provider repeated its pagination cursor.")
            seen.add(cursor)

    @classmethod
    def spec(cls):
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name=cls.label,
            documentation_url=cls.docs,
            config_schema={
                "type": "object",
                "required": ["hostname"],
                "properties": {
                    "hostname": {
                        "type": "string",
                        "title": "Tenant hostname",
                        "description": "Hostname ending in " + cls.suffix,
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
                        SECRET_MARKER: True,
                    }
                },
            },
            features={"supports_incremental": False, "trigger_modes": ["manual", "scheduled"]},
        )


@SourceRegistry.register
class SalesforceSource(ServiceRecordSource):
    connector_type = "salesforce"
    key, label, stream_names = "Id", "Salesforce", ["cases"]
    suffix = ".my.salesforce.com"
    resource = "/services/data/v61.0/query"
    write_path = "/services/data/v61.0/sobjects/Case"
    docs = "https://developer.salesforce.com/docs/platform/api-rest/guide/using-resources-working-with-records.html"

    def page(self, cursor, size):
        fields = (
            "Id,CaseNumber,Subject,Description,Origin,Status,Priority,CreatedDate,LastModifiedDate"
        )
        query = f"SELECT {fields} FROM Case ORDER BY Id"
        if size == 1:
            query += " LIMIT 1"
        url = self.base + cursor if cursor else self.api.endpoint + "?" + urlencode({"q": query})
        data = self.api.get(url)
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("records"), list)
            or type(data.get("done")) is not bool
        ):
            raise ManufacturingApiError("Salesforce returned an invalid case page.")
        following = None if data["done"] else data.get("nextRecordsUrl")
        if not data["done"] and (
            not isinstance(following, str)
            or not re.fullmatch(re.escape(self.resource) + r"/[A-Za-z0-9-]+", following)
            or following == cursor
        ):
            raise ManufacturingApiError("Salesforce returned an invalid query locator.")
        return data["records"], following


@SourceRegistry.register
class ServiceNowSource(ServiceRecordSource):
    connector_type = "servicenow"
    key, label, stream_names = "sys_id", "ServiceNow", ["incidents"]
    suffix = ".service-now.com"
    resource = write_path = "/api/now/v2/table/incident"
    docs = "https://www.servicenow.com/docs/r/api-reference/rest-apis/c_TableAPI.html"

    def page(self, cursor, size):
        offset = cursor or 0
        url = (
            self.api.endpoint
            + "?"
            + urlencode(
                {"sysparm_limit": size, "sysparm_offset": offset, "sysparm_query": "ORDERBYsys_id"}
            )
        )
        data, headers = self.api.get_with_headers(url)
        if not isinstance(data, dict) or not isinstance(data.get("result"), list):
            raise ManufacturingApiError("ServiceNow returned an invalid incident page.")
        links = next((v for k, v in headers.items() if k.lower() == "link"), "")
        return data["result"], offset + size if 'rel="next"' in links or len(
            data["result"]
        ) == size else None
