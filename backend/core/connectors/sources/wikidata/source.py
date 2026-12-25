"""Source implementation for Wikidata SPARQL results."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Callable, ClassVar, Optional

import httpx

from backend.core.connectors.sources.base import Source, SourceOutputKind, Stream
from backend.core.connectors.sources.config_coerce import coerce_int
from backend.core.connectors.sources.errors import (
    ConnectorError,
    ConnectorErrorKind,
    classify_common_errors,
    classify_http_status_error,
    truncate_error_message,
)
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import ConfigSpec
from backend.core.connectors.sources.tabular_sync import commit_tabular_table
from backend.core.connectors.sources.wikidata.config import (
    _DEFAULT_MAX_RESULTS,
    _DEFAULT_OUTPUT_TABLE_NAME,
    _DEFAULT_TIMEOUT_SECONDS,
    _DEFAULT_USER_AGENT,
    _MAX_MAX_RESULTS,
    _MAX_TIMEOUT_SECONDS,
    _MIN_MAX_RESULTS,
    _MIN_TIMEOUT_SECONDS,
    _WIKIDATA_SPARQL_ENDPOINT,
    WikidataConfigError,
    _coerce_primary_key_var,
    _coerce_query,
)
from backend.core.connectors.sources.wikidata.spec import build_wikidata_spec
from backend.core.connectors.sources.wikidata.stream import WikidataQueryStream

if TYPE_CHECKING:
    from sqlmodel import Session

logger = logging.getLogger(__name__)


@SourceRegistry.register
class WikidataSource(Source):
    """Wikidata SPARQL connector."""

    connector_type: ClassVar[str] = "wikidata"
    OUTPUT_KINDS = ("tables",)
    SCOPE_FIELDS: ClassVar[list[str]] = ["query", "editable_items"]
    DEFAULT_ENTITY_MODEL = "latest_per_identity"

    @classmethod
    def predict_table_names(cls, config: dict[str, Any]) -> Optional[list[str]]:
        name = config.get("output_table_name")
        if isinstance(name, str) and name.strip():
            return [name.strip()]
        return [_DEFAULT_OUTPUT_TABLE_NAME]

    @classmethod
    def preview_output_kinds(cls, config: dict[str, Any]) -> tuple[SourceOutputKind, ...]:
        del config
        return ("tables",)

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials, config)

        self._query: str = _coerce_query(config.get("query"))
        self._primary_key_var: Optional[str] = _coerce_primary_key_var(
            config.get("primary_key_var")
        )

        raw_name = config.get("output_table_name")
        self._output_table_name: str = (
            raw_name.strip()
            if isinstance(raw_name, str) and raw_name.strip()
            else _DEFAULT_OUTPUT_TABLE_NAME
        )

        raw_ua = config.get("user_agent")
        self._user_agent: str = (
            raw_ua.strip() if isinstance(raw_ua, str) and raw_ua.strip() else _DEFAULT_USER_AGENT
        )

        self._max_results: int = coerce_int(
            config.get("max_results"),
            field="max_results",
            default=_DEFAULT_MAX_RESULTS,
            minimum=_MIN_MAX_RESULTS,
            maximum=_MAX_MAX_RESULTS,
            error_class=WikidataConfigError,
        )
        self._timeout_seconds: int = coerce_int(
            config.get("request_timeout_seconds"),
            field="request_timeout_seconds",
            default=_DEFAULT_TIMEOUT_SECONDS,
            minimum=_MIN_TIMEOUT_SECONDS,
            maximum=_MAX_TIMEOUT_SECONDS,
            error_class=WikidataConfigError,
        )

        self._accumulator: list[dict[str, Any]] = []
        self._variables: list[str] = []
        self._chosen_pk_var: Optional[str] = None

    def __repr__(self) -> str:
        return (
            f"<WikidataSource query_chars={len(self._query)} "
            f"output_table={self._output_table_name!r}>"
        )

    def check_connection(self) -> tuple[bool, Optional[str]]:
        headers = {
            "User-Agent": self._user_agent,
            "Accept": "application/sparql-results+json",
        }
        try:
            with httpx.Client(timeout=15.0, headers=headers) as client:
                resp = client.get(_WIKIDATA_SPARQL_ENDPOINT, params={"query": self._query})
        except Exception as exc:
            common = classify_common_errors(exc)
            if common is not None:
                return False, common.message
            return False, truncate_error_message(exc)
        if resp.status_code == 400:
            return False, "WDQS rejected the query (HTTP 400); check SPARQL syntax."
        if resp.status_code == 429:
            return False, "WDQS rate-limited the connection check."
        if resp.status_code >= 400:
            return False, f"WDQS returned HTTP {resp.status_code}."
        try:
            body = resp.json()
        except ValueError:
            return False, "WDQS returned non-JSON body."
        head = body.get("head") if isinstance(body, dict) else None
        variables = head.get("vars") if isinstance(head, dict) else None
        if not isinstance(variables, list) or not variables:
            return False, (
                "WDQS response did not project any variables; ensure the "
                "query is a SELECT with at least one projected variable."
            )
        return True, None

    def streams(self) -> list[Stream]:
        return [WikidataQueryStream(source=self)]

    def materialized_source_path(self, stream: Stream) -> Optional[str]:
        del stream
        return f"wikidata:{self._output_table_name}"

    def finalize_sync(
        self,
        *,
        session_factory: Callable[[], "Session"],
        connector: Any,
        processed_document_ids: list[Any],
    ) -> dict[str, Any]:
        del processed_document_ids
        if not self._accumulator:
            return {}
        pk_var = self._chosen_pk_var or self._variables[0]
        table = commit_tabular_table(
            session_factory=session_factory,
            connector=connector,
            rows=self._accumulator,
            display_name=self._output_table_name,
            source_path=f"wikidata:{self._output_table_name}",
            key_columns=[pk_var],
        )
        self._accumulator.clear()
        if not table:
            return {}
        table["primary_key"] = pk_var
        logger.info(
            "wikidata finalize_sync: connector=%s table=%s rows=%d pk=%s mode=%s",
            connector.id,
            self._output_table_name,
            table["rows"],
            pk_var,
            table["mode"],
        )
        return {"wikidata": {"tables": [table]}}

    @classmethod
    def spec(cls) -> ConfigSpec:
        return build_wikidata_spec(cls.connector_type)

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        common = classify_common_errors(exc)
        if common is not None:
            return common
        if isinstance(exc, WikidataConfigError):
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
