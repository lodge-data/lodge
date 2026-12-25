"""Registered ClinicalTrials.gov connector source."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Callable, ClassVar, Optional

import httpx

from backend.core.connectors.sources.base import Source, SourceOutputKind, Stream
from backend.core.connectors.sources.clinicaltrials_gov.config import (
    _CTG_STUDIES_API,
    _DEFAULT_MAX_STUDIES,
    _DEFAULT_PAGE_SIZE,
    _DEFAULT_TIMEOUT_SECONDS,
    _DEFAULT_USER_AGENT,
    _MAX_MAX_STUDIES,
    _MAX_PAGE_SIZE,
    _MAX_TIMEOUT_SECONDS,
    _MIN_MAX_STUDIES,
    _MIN_PAGE_SIZE,
    _MIN_TIMEOUT_SECONDS,
    _TABLE_DEFS,
    ClinicalTrialsGovConfigError,
    _output_prefix,
    _query_term,
)
from backend.core.connectors.sources.clinicaltrials_gov.spec import (
    clinicaltrials_gov_config_spec,
)
from backend.core.connectors.sources.clinicaltrials_gov.stream import (
    ClinicalTrialsGovStudiesStream,
)
from backend.core.connectors.sources.config_coerce import coerce_int
from backend.core.connectors.sources.errors import (
    ConnectorError,
    ConnectorErrorKind,
    classify_common_errors,
    classify_http_status_error,
    truncate_error_message,
)
from backend.core.connectors.sources.http_retry import async_httpx_request_with_retries
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import ConfigSpec
from backend.core.connectors.sources.tabular_sync import commit_tabular_table

if TYPE_CHECKING:
    from sqlmodel import Session

logger = logging.getLogger(__name__)


@SourceRegistry.register
class ClinicalTrialsGovSource(Source):
    connector_type: ClassVar[str] = "clinicaltrials_gov"
    OUTPUT_KINDS = ("tables",)
    SCOPE_FIELDS: ClassVar[list[str]] = ["query_term"]
    DEFAULT_ENTITY_MODEL = "row_per_entity"

    @classmethod
    def predict_table_names(cls, config: dict[str, Any]) -> Optional[list[str]]:
        prefix = _output_prefix(config.get("output_prefix"))
        return [f"{prefix} {suffix}" for _key, suffix, _keys in _TABLE_DEFS]

    @classmethod
    def preview_output_kinds(cls, config: dict[str, Any]) -> tuple[SourceOutputKind, ...]:
        del config
        return ("tables",)

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials, config)
        self._query_term = _query_term(config.get("query_term"))
        self._max_studies = coerce_int(
            config.get("max_studies"),
            field="max_studies",
            default=_DEFAULT_MAX_STUDIES,
            minimum=_MIN_MAX_STUDIES,
            maximum=_MAX_MAX_STUDIES,
            error_class=ClinicalTrialsGovConfigError,
        )
        self._page_size = coerce_int(
            config.get("page_size"),
            field="page_size",
            default=_DEFAULT_PAGE_SIZE,
            minimum=_MIN_PAGE_SIZE,
            maximum=_MAX_PAGE_SIZE,
            error_class=ClinicalTrialsGovConfigError,
        )
        self._output_prefix = _output_prefix(config.get("output_prefix"))
        raw_ua = config.get("user_agent")
        self._user_agent = (
            raw_ua.strip() if isinstance(raw_ua, str) and raw_ua.strip() else _DEFAULT_USER_AGENT
        )
        self._timeout_seconds = coerce_int(
            config.get("request_timeout_seconds"),
            field="request_timeout_seconds",
            default=_DEFAULT_TIMEOUT_SECONDS,
            minimum=_MIN_TIMEOUT_SECONDS,
            maximum=_MAX_TIMEOUT_SECONDS,
            error_class=ClinicalTrialsGovConfigError,
        )
        self._accumulators: dict[str, list[dict[str, Any]]] = {
            key: [] for key, _suffix, _keys in _TABLE_DEFS
        }
        self._seen_nct_ids: set[str] = set()

    def __repr__(self) -> str:
        return (
            f"<ClinicalTrialsGovSource query_length={len(self._query_term)} "
            f"max_studies={self._max_studies}>"
        )

    def check_connection(self) -> tuple[bool, Optional[str]]:
        params = {
            "format": "json",
            "query.term": self._query_term,
            "pageSize": "1",
        }
        try:
            with httpx.Client(timeout=15.0, headers={"User-Agent": self._user_agent}) as client:
                resp = client.get(_CTG_STUDIES_API, params=params)
        except Exception as exc:
            common = classify_common_errors(exc)
            if common is not None:
                return False, common.message
            return False, truncate_error_message(exc)
        if resp.status_code == 400:
            return False, "ClinicalTrials.gov rejected the search query (HTTP 400)."
        if resp.status_code == 429:
            return False, "ClinicalTrials.gov rate-limited the connection check."
        if resp.status_code >= 400:
            return False, f"ClinicalTrials.gov returned HTTP {resp.status_code}."
        try:
            body = resp.json()
        except ValueError:
            return False, "ClinicalTrials.gov returned non-JSON body."
        if not isinstance(body, dict) or "studies" not in body:
            return False, "ClinicalTrials.gov response missing 'studies' field."
        return True, None

    def streams(self) -> list[Stream]:
        return [ClinicalTrialsGovStudiesStream(source=self)]

    def materialized_source_path(self, stream: Stream) -> Optional[str]:
        del stream
        return f"clinicaltrials_gov:{self._output_prefix}"

    def finalize_sync(
        self,
        *,
        session_factory: Callable[[], "Session"],
        connector: Any,
        processed_document_ids: list[Any],
    ) -> dict[str, Any]:
        del processed_document_ids
        tables: list[dict[str, Any]] = []
        for key, suffix, key_columns in _TABLE_DEFS:
            table = commit_tabular_table(
                session_factory=session_factory,
                connector=connector,
                rows=self._accumulators[key],
                display_name=f"{self._output_prefix} {suffix}",
                source_path=f"clinicaltrials_gov:{self._output_prefix}:{key}",
                key_columns=key_columns,
            )
            if table:
                tables.append(table)
        for rows in self._accumulators.values():
            rows.clear()
        self._seen_nct_ids.clear()
        if not tables:
            return {}
        logger.info(
            "clinicaltrials_gov finalize_sync: connector=%s query=%r tables=%d",
            connector.id,
            self._query_term[:120],
            len(tables),
        )
        return {"clinicaltrials_gov": {"tables": tables}}

    @classmethod
    def spec(cls) -> ConfigSpec:
        return clinicaltrials_gov_config_spec(cls.connector_type)

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        common = classify_common_errors(exc)
        if common is not None:
            return common
        if isinstance(exc, ClinicalTrialsGovConfigError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.CONFIG_INVALID,
                message=truncate_error_message(exc),
            )
        if isinstance(exc, httpx.HTTPStatusError):
            return classify_http_status_error(exc, status_400=ConnectorErrorKind.CONFIG_INVALID)
        if isinstance(exc, httpx.HTTPError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.NETWORK,
                message=truncate_error_message(exc),
            )
        return ConnectorError.from_kind(
            ConnectorErrorKind.UNKNOWN,
            message=truncate_error_message(exc),
        )

    async def _fetch_page(
        self,
        client: httpx.AsyncClient,
        *,
        page_token: str | None,
        page_size: int,
    ) -> Optional[dict[str, Any]]:
        params: dict[str, str] = {
            "format": "json",
            "query.term": self._query_term,
            "pageSize": str(page_size),
        }
        if page_token:
            params["pageToken"] = page_token
        try:
            resp = await async_httpx_request_with_retries(
                client,
                "GET",
                _CTG_STUDIES_API,
                params=params,
            )
        except httpx.HTTPError as exc:
            logger.warning(
                "clinicaltrials_gov: fetch failed query_length=%d error=%s",
                len(self._query_term),
                truncate_error_message(exc),
            )
            return None
        if resp.status_code >= 400:
            logger.warning(
                "clinicaltrials_gov: API returned HTTP %d for query_length=%d",
                resp.status_code,
                len(self._query_term),
            )
            return None
        try:
            body = resp.json()
        except ValueError:
            logger.warning("clinicaltrials_gov: API returned non-JSON body")
            return None
        return body if isinstance(body, dict) else None
