"""Salesloft API v2 reads and writes for one connected team."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

from backend.core.connectors.providers.rest_api import ProviderApi, ProviderClient


def _error_detail(body: Any) -> str:
    if not isinstance(body, dict):
        return ""
    parts = []
    if body.get("error"):
        parts.append(str(body["error"]))
    errors = body.get("errors")
    if isinstance(errors, dict):
        for field, messages in errors.items():
            listed = messages if isinstance(messages, list) else [messages]
            parts.append(f"{field}: {', '.join(str(message) for message in listed)}")
    elif isinstance(errors, list):
        parts.extend(str(error) for error in errors)
    return "; ".join(parts)


SALESLOFT = ProviderApi(
    connector_type="salesloft",
    display_name="Salesloft",
    origin="https://api.salesloft.com",
    request_id_headers=("x-request-id", "x-salesloft-request-id"),
    error_detail=_error_detail,
)

# Readable object types: table label and list endpoint.
OBJECTS: dict[str, tuple[str, str]] = {
    "people": ("People", "/v2/people"),
    "accounts": ("Accounts", "/v2/accounts"),
    "cadences": ("Cadences", "/v2/cadences"),
    "cadence_memberships": ("Cadence Memberships", "/v2/cadence_memberships"),
    "email_activities": ("Email Activities", "/v2/activities/emails"),
    "call_activities": ("Call Activities", "/v2/activities/calls"),
}
DEFAULT_OBJECTS = ["people", "accounts", "cadences", "cadence_memberships"]

PAGE_SIZE = 100


class SalesloftClient(ProviderClient):
    def me(self) -> dict[str, Any]:
        data = _data(self.read("GET", "/v2/me"))
        team = data.get("team") if isinstance(data, dict) else None
        if not isinstance(team, dict) or team.get("id") in (None, ""):
            raise SALESLOFT.fail("Salesloft did not identify the connected team.", response=data)
        return data

    async def pages(self, object_type: str) -> AsyncIterator[list[dict[str, Any]]]:
        """Every record, oldest change first, walking an ``updated_at`` cursor.

        Salesloft charges extra for page numbers above 100, so the cursor
        advances to the last change seen and restarts at page one. Records
        sharing the cursor's timestamp are skipped once already returned.
        """
        path = OBJECTS[object_type][1]
        cursor: str | None = None
        returned_at_cursor: set[Any] = set()
        page = 1
        while True:
            params: dict[str, Any] = {
                "per_page": PAGE_SIZE,
                "page": page,
                "sort_by": "updated_at",
                "sort_direction": "ASC",
            }
            if cursor is not None:
                params["updated_at[gte]"] = cursor
            records = _records(await asyncio.to_thread(self.read, "GET", path, params=params))
            fresh = [
                record
                for record in records
                if not (record.get("updated_at") == cursor and record["id"] in returned_at_cursor)
            ]
            if fresh:
                yield fresh
            if len(records) < PAGE_SIZE:
                return
            last = records[-1].get("updated_at")
            if not isinstance(last, str) or not last:
                raise SALESLOFT.fail(
                    f"Salesloft returned {object_type} without updated_at; cannot page safely.",
                    response={"data": records[-1:]},
                )
            if last == cursor:
                # A whole page shares one timestamp: keep paging within it.
                page += 1
            else:
                cursor, page, returned_at_cursor = last, 1, set()
            returned_at_cursor.update(
                record["id"] for record in records if record.get("updated_at") == cursor
            )

    def get(self, path: str) -> dict[str, Any]:
        data = _data(self.read("GET", path))
        if not isinstance(data, dict) or data.get("id") in (None, ""):
            raise SALESLOFT.fail("Salesloft returned a malformed record.", response=data)
        return data


def _data(body: Any) -> Any:
    if not isinstance(body, dict) or "data" not in body:
        raise SALESLOFT.fail("Salesloft returned a malformed response.", response=body)
    return body["data"]


def _records(body: Any) -> list[dict[str, Any]]:
    records = _data(body)
    if not isinstance(records, list) or any(
        not isinstance(record, dict) or record.get("id") in (None, "") for record in records
    ):
        raise SALESLOFT.fail("Salesloft returned malformed records.", response=body)
    return records
