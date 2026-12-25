"""ZoomInfo Enterprise API: free searches and credit-spending contact enrichment."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator, Callable
from typing import Any

from backend.core.connectors.providers.rest_api import ProviderApi, ProviderApiError, ProviderClient
from backend.core.connectors.providers.zoominfo.auth import ORIGIN, ZoomInfoTokens

SEARCH_KINDS = {"contact": "/search/contact", "company": "/search/company"}
ENRICH_CONTACT_PATH = "/enrich/contact"
USAGE_PATH = "/lookup/usage"
# ZoomInfo's maximum results per page.
PAGE_SIZE = 100
# Output fields requested from enrichment unless the connection lists its own.
DEFAULT_OUTPUT_FIELDS = (
    "id",
    "firstName",
    "lastName",
    "email",
    "phone",
    "mobilePhone",
    "jobTitle",
    "companyId",
    "companyName",
)


def _error_detail(body: Any) -> str:
    if not isinstance(body, dict):
        return ""
    parts = [
        str(body[key])
        for key in ("message", "error", "errorMessage")
        if isinstance(body.get(key), str) and body[key]
    ]
    return " ".join(parts)


def _error_id(body: Any) -> str | None:
    value = body.get("errorId") if isinstance(body, dict) else None
    return str(value) if value else None


ZOOMINFO = ProviderApi(
    connector_type="zoominfo",
    display_name="ZoomInfo",
    origin=ORIGIN,
    request_id_headers=("x-request-id", "x-correlation-id"),
    error_detail=_error_detail,
    body_request_id=_error_id,
)


class ZoomInfoClient(ProviderClient):
    """Requests with the cached JWT; a 401 signs in again and repeats the request once."""

    def __init__(self, api: ProviderApi, token: ZoomInfoTokens, **kwargs: Any) -> None:
        self._sent = threading.local()

        def remember(action: str) -> str:
            self._sent.token = token(action)
            return self._sent.token

        super().__init__(api, remember, **kwargs)
        self.tokens = token

    def _send(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            return super()._send(method, path, **kwargs)
        except ProviderApiError as exc:
            # A sign-in failure carries its own kind and is final; only a 401 from
            # the API itself means the cached token went stale.
            rejected = getattr(self._sent, "token", None)
            if exc.status_code != 401 or exc.kind is not None or rejected is None:
                raise
            # ZoomInfo refused the token before processing anything, so repeating
            # the request after signing in again cannot apply it twice.
            self.tokens.invalidate(rejected)
        return super()._send(method, path, **kwargs)

    def usage(self) -> list[dict[str, Any]]:
        """The account's request and record limits. Free, and proves the sign-in works."""
        data = self.read("GET", USAGE_PATH)
        usage = data.get("usage") if isinstance(data, dict) else None
        if not isinstance(usage, list):
            raise ZOOMINFO.fail("ZoomInfo returned malformed usage data.", response=data)
        return usage

    async def search_pages(
        self, kind: str, filters: dict[str, Any]
    ) -> AsyncIterator[list[dict[str, Any]]]:
        """Every match of one saved search, a page at a time. Searches spend no credits."""
        path = SEARCH_KINDS[kind]
        seen = 0
        page = 1
        while True:
            body = {**filters, "rpp": PAGE_SIZE, "page": page}
            try:
                data = await asyncio.to_thread(self.read, "POST", path, body=body)
            except ProviderApiError as exc:
                raise _pagination_limit(exc, seen) or exc from exc
            rows = data.get("data") if isinstance(data, dict) else None
            total = data.get("maxResults") if isinstance(data, dict) else None
            if not isinstance(rows, list) or not isinstance(total, int):
                raise ZOOMINFO.fail("ZoomInfo returned a malformed search page.", response=data)
            if any(not isinstance(row, dict) or row.get("id") in (None, "") for row in rows):
                raise ZOOMINFO.fail(
                    "ZoomInfo returned a search result without an id.", response=data
                )
            if rows:
                yield rows
            seen += len(rows)
            if seen >= total:
                return
            if not rows:
                raise ZOOMINFO.fail(
                    f"ZoomInfo matched {total} records but stopped returning pages after "
                    f"{seen}. Lodge does not sync a partial result.",
                    response=data,
                )
            page += 1

    def enrich_contact(
        self,
        person_id: str,
        output_fields: list[str],
        *,
        action: str,
        before_write: Callable[[], None] | None,
    ) -> dict[str, Any] | None:
        """Redeem one contact (one credit). ``None`` when ZoomInfo has no match."""
        data = self.write(
            "POST",
            ENRICH_CONTACT_PATH,
            action=action,
            before_write=before_write,
            body={
                "matchPersonInput": [{"personId": person_id}],
                "outputFields": output_fields,
            },
        )
        results = (data.get("data") or {}).get("result") if isinstance(data, dict) else None
        if not isinstance(results, list) or len(results) != 1 or not isinstance(results[0], dict):
            raise ZOOMINFO.fail("ZoomInfo returned a malformed enrichment response.", response=data)
        matches = results[0].get("data")
        if not matches:
            return None
        if not isinstance(matches, list) or not isinstance(matches[0], dict):
            raise ZOOMINFO.fail("ZoomInfo returned a malformed enrichment match.", response=data)
        return matches[0]


def _pagination_limit(exc: ProviderApiError, seen: int) -> ProviderApiError | None:
    """ZoomInfo refuses to page past a fixed depth; say so instead of returning a partial list."""
    text = str(exc).lower()
    if exc.status_code == 400 and "pagination" in text:
        return ZOOMINFO.fail(
            f"This ZoomInfo search matches more records than ZoomInfo will page through "
            f"(it stopped after {seen}). Add filters so the search matches fewer records, "
            "or split it into several searches. Lodge does not sync a partial result.",
            status_code=400,
            response=exc.response,
            request_id=exc.request_id,
        )
    return None
