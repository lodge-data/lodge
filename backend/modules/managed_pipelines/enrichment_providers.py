"""Provider clients for the geocode and web-enrichment pipeline steps.

The HTTP contracts are carried over from the retired managed-transform
providers: Nominatim search (``jsonv2``, one result, client-side rate
limiting for the shared public service) and the Exa search API
(``x-api-key`` header, bounded retry on 429/5xx, highlight-first
snippets).
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol, Sequence

import httpx

from backend.core.connectors.sources.http_retry import httpx_request_with_retries
from backend.core.web_search import WEB_SEARCH_RECENCY_WINDOW, WebSearchResult

logger = logging.getLogger(__name__)

NOMINATIM_BASE_URL = "https://nominatim.openstreetmap.org/search"
NOMINATIM_USER_AGENT = "Lodge geocode step"
NOMINATIM_TIMEOUT_SECONDS = 10.0
# Nominatim is a shared public service whose usage policy allows at most
# one request per second; the client enforces the gap between calls.
NOMINATIM_MIN_REQUEST_INTERVAL_SECONDS = 1.0

AZURE_MAPS_API_URL = "https://atlas.microsoft.com"
AZURE_MAPS_API_VERSION = "2025-01-01"
AZURE_MAPS_TOKEN_SCOPE = "https://atlas.microsoft.com/.default"
AZURE_MAPS_TIMEOUT_SECONDS = 30.0
AZURE_MAPS_BATCH_SIZE = 100
_AZURE_MAPS_RETRY_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
_AZURE_MAPS_RETRY_ATTEMPTS = 3

EXA_TIMEOUT_SECONDS = 20.0
EXA_SEARCH_TYPE = "auto"
_EXA_RETRY_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
_EXA_RETRY_ATTEMPTS = 3
_EXA_RETRY_BASE_DELAY_SECONDS = 1.0
_EXA_RETRY_MAX_DELAY_SECONDS = 8.0

_AUTH_HTTP_STATUS = frozenset({401, 403})
_USER_ATTRIBUTABLE_HTTP_STATUS = frozenset({400, 401, 403, 404, 422, 429})
_SNIPPET_MAX_LENGTH = 2_000


class EnrichmentProviderError(Exception):
    """One provider lookup failed; the affected row passes through unchanged."""


class EnrichmentAuthError(EnrichmentProviderError):
    """The provider rejected our credentials; the whole node must fail loud."""


@dataclass(frozen=True)
class GeocodeResult:
    latitude: float
    longitude: float
    display_name: str | None


GeocodeOutcome = GeocodeResult | None | EnrichmentProviderError


class Geocoder(Protocol):
    provider_name: str
    batch_size: int

    @property
    def cache_contract(self) -> dict[str, str]: ...

    def geocode_batch(self, queries: Sequence[str]) -> dict[str, GeocodeOutcome]: ...


class NominatimGeocoder:
    provider_name = "nominatim"
    batch_size = 1

    def __init__(
        self,
        *,
        base_url: str = NOMINATIM_BASE_URL,
        user_agent: str = NOMINATIM_USER_AGENT,
        timeout_seconds: float = NOMINATIM_TIMEOUT_SECONDS,
        min_request_interval_seconds: float = NOMINATIM_MIN_REQUEST_INTERVAL_SECONDS,
    ) -> None:
        self._base_url = base_url
        self._headers = {"User-Agent": user_agent}
        self._timeout_seconds = timeout_seconds
        self._min_request_interval_seconds = min_request_interval_seconds
        self._last_request_at: float | None = None

    def geocode(self, query: str) -> GeocodeResult | None:
        """Return the best geocode for ``query`` or ``None`` when no match exists."""
        self._respect_rate_limit()
        try:
            try:
                with httpx.Client(
                    timeout=self._timeout_seconds,
                    follow_redirects=False,
                    headers=self._headers,
                ) as client:
                    response = httpx_request_with_retries(
                        client,
                        "GET",
                        self._base_url,
                        params={"q": query, "format": "jsonv2", "limit": "1"},
                    )
            except httpx.TimeoutException as exc:
                raise EnrichmentProviderError("geocoding provider timed out") from exc
            except httpx.HTTPError as exc:
                logger.exception("geocoding provider request failed")
                raise EnrichmentProviderError(
                    "geocoding provider request failed; see server logs"
                ) from exc
        finally:
            self._last_request_at = time.monotonic()

        if 300 <= response.status_code < 400:
            raise EnrichmentProviderError("geocoding provider returned a redirect")
        if response.status_code in _USER_ATTRIBUTABLE_HTTP_STATUS:
            raise EnrichmentProviderError(
                f"geocoding provider rejected the request with HTTP {response.status_code}"
            )
        if response.status_code >= 400:
            raise EnrichmentProviderError(
                f"geocoding provider returned HTTP {response.status_code}"
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise EnrichmentProviderError("geocoding provider returned invalid JSON") from exc
        if not isinstance(payload, list) or not payload:
            return None
        first = payload[0]
        if not isinstance(first, dict):
            return None
        try:
            latitude = float(first["lat"])
            longitude = float(first["lon"])
        except (KeyError, TypeError, ValueError) as exc:
            raise EnrichmentProviderError("geocoding provider response is missing lat/lon") from exc
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            raise EnrichmentProviderError("geocoding provider returned out-of-range coordinates")
        return GeocodeResult(
            latitude=latitude,
            longitude=longitude,
            display_name=_optional_string(first.get("display_name")),
        )

    @property
    def cache_contract(self) -> dict[str, str]:
        return {"base_url": self._base_url, "response_format": "jsonv2"}

    def geocode_batch(self, queries: Sequence[str]) -> dict[str, GeocodeOutcome]:
        outcomes: dict[str, GeocodeOutcome] = {}
        for query in queries:
            try:
                outcomes[query] = self.geocode(query)
            except EnrichmentProviderError as exc:
                outcomes[query] = exc
        return outcomes

    def _respect_rate_limit(self) -> None:
        if self._last_request_at is None:
            return
        wait = self._min_request_interval_seconds - (time.monotonic() - self._last_request_at)
        if wait > 0:
            time.sleep(wait)


class AzureMapsGeocoder:
    """Azure Maps batch geocoder authenticated with Microsoft Entra ID."""

    provider_name = "azure_maps"
    batch_size = AZURE_MAPS_BATCH_SIZE

    def __init__(
        self,
        *,
        client_id: str,
        api_url: str = AZURE_MAPS_API_URL,
        api_version: str = AZURE_MAPS_API_VERSION,
        timeout_seconds: float = AZURE_MAPS_TIMEOUT_SECONDS,
        credential: Any | None = None,
    ) -> None:
        self._client_id = client_id.strip()
        if not self._client_id:
            raise EnrichmentAuthError(
                "Azure Maps geocoding is not configured; set the Maps account client ID"
            )
        self._api_url = api_url.rstrip("/")
        self._api_version = api_version.strip()
        self._timeout_seconds = timeout_seconds
        if credential is None:
            try:
                from azure.identity import DefaultAzureCredential
            except ImportError as exc:  # pragma: no cover - installed in production
                raise EnrichmentAuthError(
                    "azure-identity is required for Azure Maps geocoding"
                ) from exc
            credential = DefaultAzureCredential(exclude_interactive_browser_credential=True)
        self._credential = credential

    @property
    def cache_contract(self) -> dict[str, str]:
        return {
            "api_url": self._api_url,
            "api_version": self._api_version,
            "top": "1",
            "quality_gate": "high-confidence-direct-v2",
        }

    def geocode_batch(self, queries: Sequence[str]) -> dict[str, GeocodeOutcome]:
        if not queries:
            return {}
        if len(queries) > self.batch_size:
            raise ValueError(f"Azure Maps accepts at most {self.batch_size} batch items")
        try:
            token = self._credential.get_token(AZURE_MAPS_TOKEN_SCOPE).token
        except Exception as exc:
            raise EnrichmentAuthError("Azure Maps managed-identity authentication failed") from exc
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "x-ms-client-id": self._client_id,
        }
        try:
            with httpx.Client(
                timeout=self._timeout_seconds,
                follow_redirects=False,
                headers=headers,
            ) as client:
                response = httpx_request_with_retries(
                    client,
                    "POST",
                    f"{self._api_url}/geocode:batch",
                    params={"api-version": self._api_version},
                    json={"batchItems": [{"query": query, "top": 1} for query in queries]},
                    max_attempts=_AZURE_MAPS_RETRY_ATTEMPTS,
                    retry_status_codes=_AZURE_MAPS_RETRY_STATUS_CODES,
                    retry_exceptions=(httpx.TimeoutException, httpx.TransportError),
                )
        except httpx.TimeoutException as exc:
            raise EnrichmentProviderError("Azure Maps geocoding timed out") from exc
        except httpx.HTTPError as exc:
            logger.exception("Azure Maps geocoding request failed")
            raise EnrichmentProviderError(
                "Azure Maps geocoding request failed; see server logs"
            ) from exc

        if response.status_code in _AUTH_HTTP_STATUS:
            raise EnrichmentAuthError(
                f"Azure Maps rejected the managed identity with HTTP {response.status_code}"
            )
        if 300 <= response.status_code < 400:
            raise EnrichmentProviderError("Azure Maps returned a redirect")
        if response.status_code >= 400:
            raise EnrichmentProviderError(
                f"Azure Maps geocoding returned HTTP {response.status_code}"
            )
        try:
            body = response.json()
        except ValueError as exc:
            raise EnrichmentProviderError("Azure Maps geocoding returned invalid JSON") from exc
        return _parse_azure_maps_batch(queries, body)


def _parse_azure_maps_batch(queries: Sequence[str], body: Any) -> dict[str, GeocodeOutcome]:
    if not isinstance(body, dict) or not isinstance(body.get("batchItems"), list):
        raise EnrichmentProviderError("Azure Maps returned an invalid batch response")
    items = body["batchItems"]
    if len(items) != len(queries):
        raise EnrichmentProviderError("Azure Maps returned an incomplete batch response")
    outcomes: dict[str, GeocodeOutcome] = {}
    for query, item in zip(queries, items, strict=True):
        if not isinstance(item, dict):
            outcomes[query] = EnrichmentProviderError("Azure Maps returned an invalid batch item")
            continue
        if item.get("type") == "FeatureCollection":
            try:
                outcomes[query] = _parse_azure_maps_response(item)
            except EnrichmentProviderError as exc:
                outcomes[query] = exc
            continue
        error = item.get("error")
        message = error.get("message") if isinstance(error, dict) else None
        outcomes[query] = EnrichmentProviderError(
            _optional_string(message) or "Azure Maps could not process this query"
        )
    return outcomes


def _parse_azure_maps_response(body: dict[str, Any]) -> GeocodeResult | None:
    features = body.get("features")
    if not isinstance(features, list) or not features:
        return None
    first = features[0]
    if not isinstance(first, dict):
        raise EnrichmentProviderError("Azure Maps returned an invalid feature")
    geometry = first.get("geometry")
    coordinates = geometry.get("coordinates") if isinstance(geometry, dict) else None
    if not isinstance(coordinates, list) or len(coordinates) < 2:
        raise EnrichmentProviderError("Azure Maps response is missing coordinates")
    try:
        longitude = float(coordinates[0])
        latitude = float(coordinates[1])
    except (TypeError, ValueError) as exc:
        raise EnrichmentProviderError("Azure Maps returned invalid coordinates") from exc
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        raise EnrichmentProviderError("Azure Maps returned out-of-range coordinates")
    properties = first.get("properties")
    if not isinstance(properties, dict):
        raise EnrichmentProviderError("Azure Maps response is missing properties")
    match_codes = properties.get("matchCodes")
    # Accept direct, high-confidence matches at the granularity the caller
    # requested, including municipalities and other geographic areas. Azure
    # may walk an unresolved address up to a broader area; reject that explicit
    # fallback so unrelated rows are not silently co-located at one centroid.
    if (
        properties.get("confidence") != "High"
        or (isinstance(match_codes, list) and "UpHierarchy" in match_codes)
    ):
        return None
    address = properties.get("address")
    display_name = address.get("formattedAddress") if isinstance(address, dict) else None
    return GeocodeResult(
        latitude=latitude,
        longitude=longitude,
        display_name=_optional_string(display_name),
    )


class ExaWebEnricher:
    provider_name = "exa"

    def __init__(
        self,
        *,
        api_key: str,
        search_api_url: str,
        timeout_seconds: float = EXA_TIMEOUT_SECONDS,
        news: bool = False,
    ) -> None:
        api_key = api_key.strip()
        if not api_key:
            raise EnrichmentAuthError("web enrichment provider exa is not configured")
        self._search_api_url = search_api_url
        self._headers = {"x-api-key": api_key}
        self._timeout_seconds = timeout_seconds
        self._news = news

    def search(
        self, query: str, *, num_results: int, recency: str | None = None
    ) -> list[WebSearchResult]:
        """Return ranked web results for ``query``, optionally news or recent only."""
        payload: dict[str, Any] = {
            "query": query,
            "type": EXA_SEARCH_TYPE,
            "numResults": int(num_results),
            "contents": {"highlights": True},
        }
        if self._news:
            payload["category"] = "news"
        if recency:
            started = datetime.now(timezone.utc) - WEB_SEARCH_RECENCY_WINDOW[recency]
            payload["startPublishedDate"] = started.isoformat()
        try:
            with httpx.Client(
                timeout=self._timeout_seconds,
                follow_redirects=False,
                headers=self._headers,
            ) as client:
                response = httpx_request_with_retries(
                    client,
                    "POST",
                    self._search_api_url,
                    json=payload,
                    max_attempts=_EXA_RETRY_ATTEMPTS,
                    base_delay_seconds=_EXA_RETRY_BASE_DELAY_SECONDS,
                    max_delay_seconds=_EXA_RETRY_MAX_DELAY_SECONDS,
                    retry_status_codes=_EXA_RETRY_STATUS_CODES,
                    retry_exceptions=(httpx.TimeoutException, httpx.TransportError),
                )
        except httpx.TimeoutException as exc:
            raise EnrichmentProviderError("web enrichment provider timed out") from exc
        except httpx.HTTPError as exc:
            logger.exception("web enrichment provider request failed")
            raise EnrichmentProviderError(
                "web enrichment provider request failed; see server logs"
            ) from exc

        if response.status_code in _AUTH_HTTP_STATUS:
            raise EnrichmentAuthError(
                f"web enrichment provider rejected the API key with HTTP {response.status_code}"
            )
        if 300 <= response.status_code < 400:
            raise EnrichmentProviderError("web enrichment provider returned a redirect")
        if response.status_code in _USER_ATTRIBUTABLE_HTTP_STATUS:
            raise EnrichmentProviderError(
                f"web enrichment provider rejected the request with HTTP {response.status_code}"
            )
        if response.status_code >= 400:
            raise EnrichmentProviderError(
                f"web enrichment provider returned HTTP {response.status_code}"
            )

        try:
            body = response.json()
        except ValueError as exc:
            raise EnrichmentProviderError("web enrichment provider returned invalid JSON") from exc
        return _parse_exa_results(body)


def _parse_exa_results(body: Any) -> list[WebSearchResult]:
    if not isinstance(body, dict):
        raise EnrichmentProviderError("web enrichment provider returned invalid JSON shape")
    raw_results = body.get("results", [])
    if raw_results is None:
        return []
    if not isinstance(raw_results, list):
        raise EnrichmentProviderError("web enrichment provider returned invalid results")
    results: list[WebSearchResult] = []
    for item in raw_results:
        if not isinstance(item, dict):
            continue
        snippet = _first_nonempty_string(item.get("highlights"))
        if snippet is None:
            snippet = _optional_string(item.get("summary"))
        if snippet is None:
            snippet = _truncate_optional_string(
                _optional_string(item.get("text")),
                max_length=_SNIPPET_MAX_LENGTH,
            )
        results.append(
            WebSearchResult(
                title=_optional_string(item.get("title")),
                url=_optional_string(item.get("url")),
                snippet=snippet,
                source_engine="exa",
                published_at=_optional_string(item.get("publishedDate")),
            )
        )
    return results


def _first_nonempty_string(value: Any) -> str | None:
    if isinstance(value, list):
        for item in value:
            text = _optional_string(item)
            if text is not None:
                return _truncate_optional_string(text, max_length=_SNIPPET_MAX_LENGTH)
        return None
    return _truncate_optional_string(_optional_string(value), max_length=_SNIPPET_MAX_LENGTH)


def _truncate_optional_string(value: str | None, *, max_length: int) -> str | None:
    if value is None or len(value) <= max_length:
        return value
    return value[:max_length].rstrip()


def _optional_string(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


__all__ = [
    "AZURE_MAPS_API_URL",
    "AZURE_MAPS_API_VERSION",
    "AzureMapsGeocoder",
    "EXA_SEARCH_TYPE",
    "EXA_TIMEOUT_SECONDS",
    "NOMINATIM_BASE_URL",
    "NOMINATIM_MIN_REQUEST_INTERVAL_SECONDS",
    "NOMINATIM_TIMEOUT_SECONDS",
    "NOMINATIM_USER_AGENT",
    "EnrichmentAuthError",
    "EnrichmentProviderError",
    "ExaWebEnricher",
    "GeocodeOutcome",
    "GeocodeResult",
    "Geocoder",
    "NominatimGeocoder",
    "WebSearchResult",
]
