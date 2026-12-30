"""Registered adaptive Web Pages connector source."""

from __future__ import annotations

import logging
import uuid
from typing import TYPE_CHECKING, Any, Callable, ClassVar, Optional

import httpx

from backend.core.connectors.sources.base import Source, SourceOutputKind, Stream
from backend.core.connectors.sources.errors import ConnectorError, classify_common_errors
from backend.core.connectors.sources.firecrawl.config import firecrawl_key
from backend.core.connectors.sources.firecrawl.durable_scrape import DurableScrapeRuntime
from backend.core.connectors.sources.firecrawl.request_operations import (
    firecrawl_check_transport,
)
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import ConfigSpec
from backend.core.connectors.sources.web_pages.config import (
    DEFAULT_FIRECRAWL_BASE_URL,
    MAX_URLS_PER_SYNC,
    WebPagesConfigError,
    bounded_int,
    public_url,
    uuid_value,
)
from backend.core.connectors.sources.web_pages.items import WebPageItem, resolve_items
from backend.core.connectors.sources.web_pages.spec import build_spec
from backend.core.connectors.sources.web_pages.stream import WebPagesStream

if TYPE_CHECKING:
    from sqlmodel import Session

logger = logging.getLogger(__name__)


@SourceRegistry.register
class WebPagesSource(Source):
    """Fetch public pages through HTTP with an automatic browser fallback."""

    connector_type: ClassVar[str] = "web_pages"
    OUTPUT_KINDS = ("tables",)
    SCOPE_FIELDS: ClassVar[list[str]] = [
        "seed_mode",
        "seed_urls",
        "seed_datatable_id",
        "seed_column",
    ]
    DEFAULT_ENTITY_MODEL = "latest_per_identity"

    @classmethod
    def predict_table_names(cls, config: dict[str, Any]) -> Optional[list[str]]:
        return [str(config.get("output_table_name") or "web_pages").strip()]

    @classmethod
    def preview_output_kinds(cls, config: dict[str, Any]) -> tuple[SourceOutputKind, ...]:
        del config
        return ("tables",)

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials, config)
        self._seed_mode = str(config.get("seed_mode") or "list")
        if self._seed_mode not in {"list", "datatable"}:
            raise WebPagesConfigError("seed_mode must be 'list' or 'datatable'")
        self._configured_urls: list[str] = []
        self._seed_datatable_id: uuid.UUID | None = None
        self._seed_column = str(config.get("seed_column") or "url").strip()
        if self._seed_mode == "list":
            values = config.get("seed_urls") or []
            if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
                raise WebPagesConfigError("seed_urls must be an array of URLs")
            if not values:
                raise WebPagesConfigError("seed_urls must contain at least one URL")
            if len(values) > MAX_URLS_PER_SYNC:
                raise WebPagesConfigError(
                    f"seed_urls exceeds the {MAX_URLS_PER_SYNC} URL sync limit"
                )
            host_decisions: dict[str, tuple[bool, str]] = {}
            self._configured_urls = list(
                dict.fromkeys(public_url(value, host_decisions=host_decisions) for value in values)
            )
        else:
            self._seed_datatable_id = uuid_value(
                config.get("seed_datatable_id"), field="seed_datatable_id"
            )
            if not self._seed_column:
                raise WebPagesConfigError("seed_column is required for DataTable inputs")

        self._strategy = str(config.get("retrieval_strategy") or "automatic")
        if self._strategy not in {"automatic", "http_only", "firecrawl_only"}:
            raise WebPagesConfigError(
                "retrieval_strategy must be automatic, http_only, or firecrawl_only"
            )
        self._output_table_name = str(config.get("output_table_name") or "web_pages").strip()
        if not self._output_table_name:
            raise WebPagesConfigError("output_table_name must not be blank")
        self._max_concurrency = bounded_int(
            config.get("max_concurrency"),
            field="max_concurrency",
            default=16,
            minimum=1,
            maximum=64,
        )
        self._max_host_concurrency = bounded_int(
            config.get("max_concurrency_per_host"),
            field="max_concurrency_per_host",
            default=4,
            minimum=1,
            maximum=16,
        )
        self._timeout_seconds = bounded_int(
            config.get("request_timeout_seconds"),
            field="request_timeout_seconds",
            default=30,
            minimum=5,
            maximum=180,
        )
        self._max_page_bytes = bounded_int(
            config.get("max_page_bytes"),
            field="max_page_bytes",
            default=5_000_000,
            minimum=1024,
            maximum=25_000_000,
        )
        self._firecrawl_base_url = str(
            config.get("firecrawl_api_base_url") or DEFAULT_FIRECRAWL_BASE_URL
        ).rstrip("/")
        if self._firecrawl_base_url != DEFAULT_FIRECRAWL_BASE_URL.rstrip("/"):
            from backend.core.connectors.sources.firecrawl.config import (
                _validate_custom_base_url,
            )

            _validate_custom_base_url(
                self._firecrawl_base_url,
                error_cls=WebPagesConfigError,
                field="firecrawl_api_base_url",
            )
        self._firecrawl_api_key = firecrawl_key(
            credentials.get("firecrawl_api_key"), self._firecrawl_base_url
        )
        if self._firecrawl_base_url == "https://api.firecrawl.dev" and not self._firecrawl_api_key:
            raise WebPagesConfigError("Firecrawl SaaS fallback requires firecrawl_api_key")

        self._session_factory: Callable[[], Session] | None = None
        self._runtime_connector: Any = None
        self._connector_project_id: uuid.UUID | None = None
        self._durable: DurableScrapeRuntime | None = None
        self._resolved_items_cache: list[WebPageItem] | None = None
        self._progress_reporter: Callable[[dict[str, Any]], None] | None = None
        self._cancel_checker: Callable[[], bool] | None = None

    def bind_runtime(self, *, session_factory: Callable[[], Session], connector: Any) -> None:
        self._session_factory = session_factory
        self._runtime_connector = connector
        self._connector_project_id = getattr(connector, "project_id", None)

    def bind_sync_job(self, job_id: Any) -> None:
        if self._session_factory is None or self._runtime_connector is None:
            raise RuntimeError("Web Pages runtime must be bound before its sync job")
        self._durable = DurableScrapeRuntime(
            session_factory=self._session_factory,
            connector=self._runtime_connector,
            job_id=uuid.UUID(str(job_id)),
            stream_name=self._output_table_name,
            display_name=self._output_table_name,
            source_path=self._materialized_source_path,
            key_columns=["url"],
            checkpoint_key="web_pages_fetch",
        )

    def reconcile_replayed_progress(
        self, prior_counts: tuple[int, int, int, int]
    ) -> tuple[int, int, int, int]:
        if not any(prior_counts):
            return prior_counts
        if self._durable is None:
            return (0, 0, 0, 0)
        return self._durable.reconcile_progress(
            prior_counts, items=[item.url for item in self._resolve_items()]
        )

    def set_progress_reporter(self, reporter: Optional[Callable[[dict[str, Any]], None]]) -> None:
        self._progress_reporter = reporter

    def set_cancel_checker(self, checker: Optional[Callable[[], bool]]) -> None:
        self._cancel_checker = checker

    def expected_total_files(self) -> int | None:
        return len(self._resolve_items())

    def streams(self) -> list[Stream]:
        return [WebPagesStream(source=self)]

    def materialized_source_path(self, stream: Stream) -> Optional[str]:
        del stream
        return self._materialized_source_path

    @property
    def _materialized_source_path(self) -> str:
        return f"web-pages:{self._output_table_name}"

    def finalize_sync(
        self,
        *,
        session_factory: Callable[[], Session],
        connector: Any,
        processed_document_ids: list[Any],
    ) -> dict[str, Any]:
        del session_factory, connector, processed_document_ids
        table = self._durable.summary() if self._durable is not None else {}
        return {"web_pages": {"tables": [table]}} if table else {}

    def check_connection(self) -> tuple[bool, Optional[str]]:
        if self._strategy == "firecrawl_only":
            try:
                with httpx.Client(
                    timeout=10,
                    headers=self._firecrawl_headers(),
                    transport=firecrawl_check_transport(),
                ) as client:
                    response = client.get(f"{self._firecrawl_base_url}/")
                available = response.status_code < 500
                return available, None if available else "Firecrawl unavailable"
            except Exception as exc:
                common = classify_common_errors(exc)
                return False, common.message if common is not None else str(exc)
        return True, None

    def categorize_error(self, exc: BaseException) -> ConnectorError:  # type: ignore[override]
        common = classify_common_errors(exc)
        return common if common is not None else super().categorize_error(exc)

    @classmethod
    def spec(cls) -> ConfigSpec:
        return build_spec(cls.connector_type)

    def _resolve_items(self) -> list[WebPageItem]:
        if self._resolved_items_cache is None:
            self._resolved_items_cache = resolve_items(self)
        return list(self._resolved_items_cache)

    def _firecrawl_headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "User-Agent": "Lodge-WebPages/1.0"}
        if self._firecrawl_api_key:
            headers["Authorization"] = f"Bearer {self._firecrawl_api_key}"
        return headers

    def _cancel_requested(self) -> bool:
        return self._cancel_checker is not None and self._cancel_checker()

    def _emit_progress(self, **payload: Any) -> None:
        if self._progress_reporter is not None:
            self._progress_reporter(payload)
