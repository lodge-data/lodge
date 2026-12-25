"""HubSpot CRM v3 reads and writes for one connected portal."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import quote

from backend.core.connectors.providers.rest_api import ProviderApi, ProviderClient


def _error_detail(body: Any) -> str:
    if not isinstance(body, dict):
        return ""
    parts = [str(body["message"])] if body.get("message") else []
    errors = body.get("errors")
    if isinstance(errors, list):
        parts.extend(
            str(error["message"])
            for error in errors
            if isinstance(error, dict) and error.get("message")
        )
    if body.get("category"):
        parts.append(f"Category: {body['category']}.")
    return " ".join(parts)


def _correlation_id(body: Any) -> str | None:
    value = body.get("correlationId") if isinstance(body, dict) else None
    return str(value) if value else None


HUBSPOT = ProviderApi(
    connector_type="hubspot",
    display_name="HubSpot",
    origin="https://api.hubapi.com",
    request_id_headers=("x-hubspot-correlation-id", "x-request-id"),
    error_detail=_error_detail,
    body_request_id=_correlation_id,
)

# Readable object types: table label and the associations kept on each row.
# Owners are not CRM objects and carry no associations.
OBJECTS: dict[str, tuple[str, tuple[str, ...]]] = {
    "contacts": ("Contacts", ("companies", "deals")),
    "companies": ("Companies", ("contacts", "deals")),
    "deals": ("Deals", ("contacts", "companies")),
    "notes": ("Notes", ("contacts", "companies", "deals")),
    "owners": ("Owners", ()),
}
DEFAULT_OBJECTS = ["contacts", "companies", "deals", "owners"]

PAGE_SIZE = 100
ENVELOPE = ("id", "createdAt", "updatedAt", "archived", "associations")


class HubSpotClient(ProviderClient):
    def account_details(self) -> dict[str, Any]:
        data = self.read("GET", "/account-info/v3/details")
        if not isinstance(data, dict) or data.get("portalId") in (None, ""):
            raise HUBSPOT.fail("HubSpot did not identify the connected account.", response=data)
        return data

    def property_names(self, object_type: str) -> list[str]:
        data = self.read("GET", f"/crm/v3/properties/{object_type}", params={"archived": "false"})
        results = data.get("results") if isinstance(data, dict) else None
        if not isinstance(results, list):
            raise HUBSPOT.fail("HubSpot returned a malformed property list.", response=data)
        names = [item["name"] for item in results if isinstance(item, dict) and item.get("name")]
        if not names:
            raise HUBSPOT.fail(f"HubSpot returned no {object_type} properties.", response=data)
        return names

    async def pages(self, object_type: str) -> AsyncIterator[list[dict[str, Any]]]:
        """Every record of one type, 100 at a time, with all properties and associations."""
        if object_type == "owners":
            for archived in ("false", "true"):
                async for page in self._walk("/crm/v3/owners", {"archived": archived}):
                    yield page
            return
        properties = await asyncio.to_thread(self.property_names, object_type)
        listing = {"archived": "false", "associations": ",".join(OBJECTS[object_type][1])}
        async for page in self._walk(f"/crm/v3/objects/{object_type}", listing):
            yield await asyncio.to_thread(self._complete, object_type, page, properties)

    async def _walk(self, path: str, params: dict[str, Any]) -> AsyncIterator[list[dict[str, Any]]]:
        """Follow HubSpot's ``after`` cursor to the last page."""
        after: str | None = None
        while True:
            page_params = {**params, "limit": PAGE_SIZE, **({"after": after} if after else {})}
            data = await asyncio.to_thread(self.read, "GET", path, params=page_params)
            results = _results(data)
            if results:
                yield results
            after = _next_after(data)
            if after is None:
                return

    def _complete(
        self, object_type: str, listed: list[dict[str, Any]], properties: list[str]
    ) -> list[dict[str, Any]]:
        """Read every property for a listed page and attach complete associations."""
        data = self.read(
            "POST",
            f"/crm/v3/objects/{object_type}/batch/read",
            body={
                "properties": properties,
                "inputs": [{"id": str(record["id"])} for record in listed],
            },
        )
        if isinstance(data, dict) and data.get("errors"):
            raise HUBSPOT.fail(
                f"HubSpot could not read every listed {object_type} record.", response=data
            )
        full = {str(record["id"]): record for record in _results(data)}
        missing = [str(record["id"]) for record in listed if str(record["id"]) not in full]
        if missing:
            raise HUBSPOT.fail(
                f"HubSpot omitted {len(missing)} listed {object_type} records from a batch read.",
                response=data,
            )
        rows = []
        for record in listed:
            detail = full[str(record["id"])]
            properties_map = detail.get("properties") or {}
            collisions = sorted(set(properties_map).intersection(ENVELOPE))
            if collisions:
                raise HUBSPOT.fail(
                    f"HubSpot {object_type} property names collide with record fields: "
                    f"{', '.join(collisions)}."
                )
            rows.append(
                {
                    "id": str(detail["id"]),
                    "createdAt": detail.get("createdAt"),
                    "updatedAt": detail.get("updatedAt"),
                    "archived": detail.get("archived", False),
                    **properties_map,
                    "associations": self._associations(object_type, record),
                }
            )
        return rows

    def _associations(self, object_type: str, record: dict[str, Any]) -> dict[str, list[str]]:
        """Associated record ids by type, following any association paging to the end."""
        listed = record.get("associations") or {}
        result: dict[str, list[str]] = {}
        for to_type in OBJECTS[object_type][1]:
            block = listed.get(to_type) or {}
            ids = [str(item["id"]) for item in block.get("results", []) if item.get("id")]
            after = _next_after(block)
            while after is not None:
                data = self.read(
                    "GET",
                    f"/crm/v4/objects/{object_type}/{quote(str(record['id']), safe='')}"
                    f"/associations/{to_type}",
                    params={"limit": 500, "after": after},
                )
                ids.extend(str(item["toObjectId"]) for item in _results(data, "toObjectId"))
                after = _next_after(data)
            result[to_type] = list(dict.fromkeys(ids))
        return result

    def get_record(
        self, object_type: str, record_id: str, properties: list[str] | None = None
    ) -> dict[str, Any]:
        """One record; ``properties`` names the properties to return besides HubSpot's defaults."""
        params = {"properties": ",".join(properties)} if properties else None
        data = self.read("GET", f"/crm/v3/objects/{object_type}/{record_id}", params=params)
        if not isinstance(data, dict) or not data.get("id"):
            raise HUBSPOT.fail("HubSpot returned a malformed record.", response=data)
        return data


def _results(data: Any, key: str = "id") -> list[dict[str, Any]]:
    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, list) or any(
        not isinstance(item, dict) or item.get(key) in (None, "") for item in results
    ):
        raise HUBSPOT.fail("HubSpot returned malformed records.", response=data)
    return results


def _next_after(data: Any) -> str | None:
    paging = data.get("paging") if isinstance(data, dict) else None
    following = paging.get("next") if isinstance(paging, dict) else None
    after = following.get("after") if isinstance(following, dict) else None
    return str(after) if after not in (None, "") else None
