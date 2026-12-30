"""Registered Firecrawl connector source."""

from __future__ import annotations

import logging
import uuid
from typing import TYPE_CHECKING, Any, Callable, ClassVar, Optional

import httpx

from backend.core.connectors.sources.base import Source, SourceOutputKind, Stream
from backend.core.connectors.sources.errors import (
    ConnectorError,
    classify_common_errors,
    truncate_error_message,
)
from backend.core.connectors.sources.firecrawl.config import (
    _DEFAULT_CRAWL_LIMIT,
    _DEFAULT_CRAWL_MAX_DEPTH,
    _DEFAULT_CRAWL_MAX_WAIT_SECONDS,
    _DEFAULT_CRAWL_POLL_INTERVAL_SECONDS,
    _DEFAULT_MAP_LIMIT,
    _DEFAULT_OUTPUT_TABLE_NAMES,
    _DEFAULT_SEARCH_COUNTRY,
    _DEFAULT_SEARCH_LANG,
    _DEFAULT_SEARCH_LIMIT,
    _DEFAULT_TIMEOUT_SECONDS,
    _HEALTH_ENDPOINT,
    _MAX_CRAWL_LIMIT,
    _MAX_CRAWL_MAX_DEPTH,
    _MAX_CRAWL_MAX_WAIT_SECONDS,
    _MAX_CRAWL_POLL_INTERVAL_SECONDS,
    _MAX_MAP_LIMIT,
    _MAX_SEARCH_LIMIT,
    _MAX_TIMEOUT_SECONDS,
    _MIN_CRAWL_LIMIT,
    _MIN_CRAWL_MAX_DEPTH,
    _MIN_CRAWL_MAX_WAIT_SECONDS,
    _MIN_CRAWL_POLL_INTERVAL_SECONDS,
    _MIN_MAP_LIMIT,
    _MIN_SEARCH_LIMIT,
    _MIN_TIMEOUT_SECONDS,
    _PRIMARY_KEYS,
    _SAAS_BASE_URL,
    _SUPPORTED_OPERATIONS,
    _USER_AGENT,
    OPERATION_CRAWL,
    OPERATION_EXTRACT,
    OPERATION_MAP,
    OPERATION_SCRAPE,
    OPERATION_SEARCH,
    FirecrawlConfigError,
    _coerce_bounded_int,
    _coerce_formats,
    _coerce_query_template,
    _coerce_string_list,
    _coerce_uuid,
    _normalize_base_url,
    _require_http_urls,
    firecrawl_key,
    native_structured_extraction_available,
)
from backend.core.connectors.sources.firecrawl.crawl_operations import (
    crawl_one,
    crawl_page_to_rows,
)
from backend.core.connectors.sources.firecrawl.durable_scrape import DurableScrapeRuntime
from backend.core.connectors.sources.firecrawl.error_classification import (
    classify_firecrawl_error,
)
from backend.core.connectors.sources.firecrawl.items import resolve_items
from backend.core.connectors.sources.firecrawl.request_operations import (
    firecrawl_check_transport,
    map_one,
    scrape_one,
    search_one,
)
from backend.core.connectors.sources.firecrawl.spec import build_firecrawl_spec
from backend.core.connectors.sources.firecrawl.stream import FirecrawlStream
from backend.core.connectors.sources.firecrawl.structured_extraction import (
    ExtractionContract,
    coerce_extraction_key_columns,
    coerce_extraction_prompt,
    extract_one,
    parse_extraction_contract,
)
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import ConfigSpec
from backend.core.connectors.sources.tabular_sync import commit_tabular_table

if TYPE_CHECKING:
    from sqlmodel import Session

logger = logging.getLogger(__name__)


@SourceRegistry.register
class FirecrawlSource(Source):
    """Validated Firecrawl scrape, extract, search, map, and crawl source."""

    connector_type: ClassVar[str] = "firecrawl"
    OUTPUT_KINDS = ("tables",)
    SCOPE_FIELDS: ClassVar[list[str]] = [
        "operation",
        "seed_mode",
        "seed_items",
        "seed_datatable_id",
        "query_template",
        "extraction_schema",
        "extraction_records_field",
        "extraction_prompt",
        "extraction_key_columns",
        "self_hosted_native_extraction_enabled",
    ]
    DEFAULT_ENTITY_MODEL = "latest_per_identity"

    @classmethod
    def predict_table_names(cls, config: dict[str, Any]) -> Optional[list[str]]:
        name = config.get("output_table_name")
        if isinstance(name, str) and name.strip():
            return [name.strip()]
        op = config.get("operation") or OPERATION_SCRAPE
        if op not in _DEFAULT_OUTPUT_TABLE_NAMES:
            return None
        return [_DEFAULT_OUTPUT_TABLE_NAMES[op]]

    @classmethod
    def preview_output_kinds(cls, config: dict[str, Any]) -> tuple[SourceOutputKind, ...]:
        del config
        return ("tables",)

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials, config)

        self._base_url: str = _normalize_base_url(config.get("api_base_url"))
        api_key = credentials.get("api_key") if isinstance(credentials, dict) else None
        self._api_key: str = firecrawl_key(api_key, self._base_url)
        if self._base_url == _SAAS_BASE_URL and not self._api_key:
            raise FirecrawlConfigError(
                "Firecrawl SaaS requires credentials.api_key. Use a self-hosted "
                "Firecrawl base URL to run without an API key."
            )

        operation = config.get("operation", OPERATION_SCRAPE)
        if operation not in _SUPPORTED_OPERATIONS:
            raise FirecrawlConfigError(
                f"config.operation must be one of {list(_SUPPORTED_OPERATIONS)}; got {operation!r}."
            )
        self._operation: str = operation
        if operation == OPERATION_EXTRACT and not native_structured_extraction_available(
            config,
            has_credentials=bool(self._api_key),
        ):
            raise FirecrawlConfigError(
                "Managed Firecrawl extract is unavailable because this self-hosted "
                "deployment has no confirmed structured-extraction provider. Use a "
                "build-mode agent task with firecrawl_extract, or configure the "
                "provider and enable self_hosted_native_extraction_enabled."
            )

        seed_mode = config.get("seed_mode")
        if seed_mode not in ("list", "datatable"):
            raise FirecrawlConfigError("config.seed_mode must be 'list' or 'datatable'.")
        self._seed_mode: str = seed_mode

        self._configured_items: list[str] = []
        self._seed_datatable_id: Optional[uuid.UUID] = None
        self._seed_column: Optional[str] = None
        self._query_template: str | None = (
            _coerce_query_template(config.get("query_template"))
            if operation == OPERATION_SEARCH
            else None
        )

        if seed_mode == "list":
            raw_items = config.get("seed_items")
            items_field = "seed_items"
            items = _coerce_string_list(raw_items, field=items_field)
            if operation in (
                OPERATION_SCRAPE,
                OPERATION_EXTRACT,
                OPERATION_MAP,
                OPERATION_CRAWL,
            ):
                _require_http_urls(items, field=items_field)
            self._configured_items = items
        else:
            self._seed_datatable_id = _coerce_uuid(
                config.get("seed_datatable_id"), field="seed_datatable_id"
            )
            raw_column = config.get("seed_column")
            if not isinstance(raw_column, str) or not raw_column.strip():
                if self._query_template is None:
                    raise FirecrawlConfigError(
                        "config.seed_column must be a non-empty string when "
                        "seed_mode='datatable', unless search query_template is set."
                    )
            else:
                self._seed_column = raw_column.strip()

        self._timeout_seconds: int = _coerce_bounded_int(
            config.get("request_timeout_seconds"),
            field="request_timeout_seconds",
            default=_DEFAULT_TIMEOUT_SECONDS,
            minimum=_MIN_TIMEOUT_SECONDS,
            maximum=_MAX_TIMEOUT_SECONDS,
        )

        raw_name = config.get("output_table_name")
        self._output_table_name: str = (
            raw_name.strip()
            if isinstance(raw_name, str) and raw_name.strip()
            else _DEFAULT_OUTPUT_TABLE_NAMES[operation]
        )

        # Scrape + scrape-of-search-results shared knobs.
        self._formats: tuple[str, ...] = _coerce_formats(config.get("formats"))
        self._only_main_content: bool = bool(config.get("only_main_content", True))
        self._extraction_contract: ExtractionContract | None = None
        self._extraction_prompt: str | None = None
        self._key_columns = list(_PRIMARY_KEYS[operation])
        if operation == OPERATION_EXTRACT:
            self._extraction_contract = parse_extraction_contract(
                config.get("extraction_schema"),
                records_field=config.get("extraction_records_field"),
            )
            self._extraction_prompt = coerce_extraction_prompt(config.get("extraction_prompt"))
            self._key_columns = coerce_extraction_key_columns(
                config.get("extraction_key_columns"),
                contract=self._extraction_contract,
            )

        self._search_limit: int = _coerce_bounded_int(
            config.get("search_limit"),
            field="search_limit",
            default=_DEFAULT_SEARCH_LIMIT,
            minimum=_MIN_SEARCH_LIMIT,
            maximum=_MAX_SEARCH_LIMIT,
        )
        self._search_lang: str = str(config.get("search_lang") or _DEFAULT_SEARCH_LANG).strip()
        self._search_country: str = str(
            config.get("search_country") or _DEFAULT_SEARCH_COUNTRY
        ).strip()
        self._scrape_search_results: bool = bool(config.get("scrape_search_results", False))

        self._map_limit: int = _coerce_bounded_int(
            config.get("map_limit"),
            field="map_limit",
            default=_DEFAULT_MAP_LIMIT,
            minimum=_MIN_MAP_LIMIT,
            maximum=_MAX_MAP_LIMIT,
        )
        self._map_include_subdomains: bool = bool(config.get("map_include_subdomains", False))
        raw_map_search = config.get("map_search")
        self._map_search: Optional[str] = (
            raw_map_search.strip()
            if isinstance(raw_map_search, str) and raw_map_search.strip()
            else None
        )

        self._crawl_limit: int = _coerce_bounded_int(
            config.get("crawl_limit"),
            field="crawl_limit",
            default=_DEFAULT_CRAWL_LIMIT,
            minimum=_MIN_CRAWL_LIMIT,
            maximum=_MAX_CRAWL_LIMIT,
        )
        self._crawl_max_depth: int = _coerce_bounded_int(
            config.get("crawl_max_depth"),
            field="crawl_max_depth",
            default=_DEFAULT_CRAWL_MAX_DEPTH,
            minimum=_MIN_CRAWL_MAX_DEPTH,
            maximum=_MAX_CRAWL_MAX_DEPTH,
        )
        self._crawl_max_wait_seconds: int = _coerce_bounded_int(
            config.get("crawl_max_wait_seconds"),
            field="crawl_max_wait_seconds",
            default=_DEFAULT_CRAWL_MAX_WAIT_SECONDS,
            minimum=_MIN_CRAWL_MAX_WAIT_SECONDS,
            maximum=_MAX_CRAWL_MAX_WAIT_SECONDS,
        )
        self._crawl_poll_interval_seconds: int = _coerce_bounded_int(
            config.get("crawl_poll_interval_seconds"),
            field="crawl_poll_interval_seconds",
            default=_DEFAULT_CRAWL_POLL_INTERVAL_SECONDS,
            minimum=_MIN_CRAWL_POLL_INTERVAL_SECONDS,
            maximum=_MAX_CRAWL_POLL_INTERVAL_SECONDS,
        )
        self._crawl_allow_external_links: bool = bool(
            config.get("crawl_allow_external_links", False)
        )

        self._session_factory: Optional[Callable[[], "Session"]] = None
        self._runtime_connector: Any = None
        self._durable_scrape: DurableScrapeRuntime | None = None
        self._connector_project_id: Optional[uuid.UUID] = None
        self._resolved_items_cache: list[str] | None = None
        self._accumulator: list[dict[str, Any]] = []
        self._progress_reporter: Optional[Callable[[dict[str, Any]], None]] = None
        self._cancel_checker: Callable[[], bool] | None = None

    def __repr__(self) -> str:
        return (
            f"<FirecrawlSource operation={self._operation!r} "
            f"base_url={self._base_url!r} seed_mode={self._seed_mode!r}>"
        )

    def bind_runtime(
        self,
        *,
        session_factory: Callable[[], "Session"],
        connector: Any,
    ) -> None:
        """Injected by the runtime after construction (see Source.bind_runtime)."""
        self._session_factory = session_factory
        self._runtime_connector = connector
        self._connector_project_id = getattr(connector, "project_id", None)

    def bind_sync_job(self, job_id: Any) -> None:
        normalized_job_id = uuid.UUID(str(job_id))
        if self._operation != OPERATION_SCRAPE:
            return
        if self._session_factory is None or self._runtime_connector is None:
            raise RuntimeError("Firecrawl runtime must be bound before its sync job")
        self._durable_scrape = DurableScrapeRuntime(
            session_factory=self._session_factory,
            connector=self._runtime_connector,
            job_id=normalized_job_id,
            stream_name=self._output_table_name,
            display_name=self._output_table_name,
            source_path=self._materialized_source_path,
            key_columns=self._key_columns,
        )

    def reconcile_replayed_progress(
        self,
        prior_counts: tuple[int, int, int, int],
    ) -> tuple[int, int, int, int]:
        if not any(prior_counts):
            return prior_counts
        if self._durable_scrape is None:
            return (0, 0, 0, 0)
        return self._durable_scrape.reconcile_progress(
            prior_counts,
            items=self._resolve_items(),
        )

    def set_progress_reporter(
        self,
        reporter: Optional[Callable[[dict[str, Any]], None]],
    ) -> None:
        self._progress_reporter = reporter

    def set_cancel_checker(self, checker: Optional[Callable[[], bool]]) -> None:
        self._cancel_checker = checker

    def expected_total_files(self) -> int | None:
        return len(self._resolve_items()) if self._durable_scrape is not None else None

    def _cancel_requested(self) -> bool:
        return self._cancel_checker is not None and self._cancel_checker()

    def _emit_progress(
        self,
        *,
        phase: str,
        phase_label: str,
        message: str,
        **counts: Any,
    ) -> None:
        if self._progress_reporter is None:
            return
        payload = {
            "phase": phase,
            "phase_label": phase_label,
            "message": message,
            **counts,
        }
        try:
            self._progress_reporter(payload)
        except Exception:
            logger.debug("Firecrawl progress reporter failed", exc_info=True)

    def check_connection(self) -> tuple[bool, Optional[str]]:
        """Confirm the configured key reaches the configured Firecrawl instance."""
        url = f"{self._base_url}{_HEALTH_ENDPOINT}"
        try:
            with httpx.Client(
                timeout=10.0,
                headers=self._auth_headers(),
                transport=firecrawl_check_transport(),
            ) as client:
                resp = client.get(url)
        except Exception as exc:
            common = classify_common_errors(exc)
            if common is not None:
                return False, common.message
            return False, truncate_error_message(exc)
        if resp.status_code in (200, 204, 404):
            return True, None
        if resp.status_code in (401, 403):
            return False, "Firecrawl rejected the API key."
        if resp.status_code == 429:
            return False, "Firecrawl rate-limited the connection check."
        return False, f"Firecrawl returned HTTP {resp.status_code}."

    def streams(self) -> list[Stream]:
        return [FirecrawlStream(source=self)]

    def materialized_source_path(self, stream: Stream) -> Optional[str]:
        del stream
        return self._materialized_source_path

    @property
    def _materialized_source_path(self) -> str:
        return f"firecrawl:{self._output_table_name}"

    def finalize_sync(
        self,
        *,
        session_factory: Callable[[], "Session"],
        connector: Any,
        processed_document_ids: list[Any],
    ) -> dict[str, Any]:
        del processed_document_ids
        if self._durable_scrape is not None:
            table = self._durable_scrape.summary()
            return {"firecrawl": {"tables": [table]}} if table else {}
        table = commit_tabular_table(
            session_factory=session_factory,
            connector=connector,
            rows=self._accumulator,
            display_name=self._output_table_name,
            source_path=self._materialized_source_path,
            key_columns=self._key_columns,
        )
        self._accumulator.clear()
        if not table:
            return {}
        logger.info(
            "firecrawl finalize_sync: connector=%s table=%s rows=%d mode=%s",
            connector.id,
            self._output_table_name,
            table["rows"],
            table["mode"],
        )
        return {"firecrawl": {"tables": [table]}}

    @classmethod
    def spec(cls) -> ConfigSpec:
        return build_firecrawl_spec(cls.connector_type)

    def categorize_error(self, exc: BaseException) -> ConnectorError:  # type: ignore[override]
        return classify_firecrawl_error(
            exc,
            base_url=self._base_url,
            timeout_seconds=self._timeout_seconds,
            max_timeout_seconds=_MAX_TIMEOUT_SECONDS,
        )

    def _auth_headers(self) -> dict[str, str]:
        headers = {
            "User-Agent": _USER_AGENT,
            "Content-Type": "application/json",
        }
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    def _resolve_items(self) -> list[str]:
        if self._resolved_items_cache is None:
            self._resolved_items_cache = resolve_items(self)
        return list(self._resolved_items_cache)

    async def _scrape_one(self, client: httpx.AsyncClient, url: str) -> dict[str, Any]:
        return await scrape_one(self, client, url)

    async def _extract_one(self, client: httpx.AsyncClient, url: str) -> list[dict[str, Any]]:
        return await extract_one(self, client, url)

    async def _search_one(self, client: httpx.AsyncClient, query: str) -> list[dict[str, Any]]:
        return await search_one(self, client, query)

    async def _map_one(self, client: httpx.AsyncClient, source_url: str) -> list[dict[str, Any]]:
        return await map_one(self, client, source_url)

    async def _crawl_one(self, client: httpx.AsyncClient, source_url: str) -> list[dict[str, Any]]:
        return await crawl_one(self, client, source_url)

    def _crawl_page_to_rows(
        self,
        *,
        source_url: str,
        crawl_id: str,
        page: Any,
        seen_urls: set[str],
    ) -> list[dict[str, Any]]:
        return crawl_page_to_rows(
            source_url=source_url,
            crawl_id=crawl_id,
            page=page,
            seen_urls=seen_urls,
        )
