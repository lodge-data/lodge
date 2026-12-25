"""Source implementation for arXiv documents."""

from __future__ import annotations

from typing import Any, Optional

import httpx

from backend.core.connectors.sources.arxiv.config import (
    ARXIV_API_URL,
    ArxivConfigError,
    _api_params,
    _normalize_config,
    _user_agent,
)
from backend.core.connectors.sources.arxiv.spec import build_arxiv_spec
from backend.core.connectors.sources.arxiv.storage import ArxivStorageProvider
from backend.core.connectors.sources.arxiv.stream import ArxivPapersStream
from backend.core.connectors.sources.base import (
    ConnectorError,
    ConnectorErrorKind,
    Source,
    Stream,
)
from backend.core.connectors.sources.errors import (
    classify_common_errors,
    classify_http_status_error,
    truncate_error_message,
)
from backend.core.connectors.sources.http_retry import httpx_request_with_retries
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import ConfigSpec


@SourceRegistry.register
class ArxivSource(Source):
    connector_type = "arxiv"
    OUTPUT_KINDS = ("documents",)
    SCOPE_FIELDS = ["query", "category"]
    DEFAULT_ENTITY_MODEL = "row_per_entity"

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials=credentials, config=config)
        self._config = _normalize_config(config)
        self._provider = ArxivStorageProvider(config=self._config)

    @property
    def provider(self) -> ArxivStorageProvider:
        return self._provider

    def check_connection(self) -> tuple[bool, Optional[str]]:
        try:
            with httpx.Client(
                timeout=10.0, headers={"User-Agent": _user_agent(self._config)}
            ) as client:
                response = httpx_request_with_retries(
                    client,
                    "GET",
                    ARXIV_API_URL,
                    params={**_api_params(self._config), "max_results": 1},
                )
                response.raise_for_status()
            return True, None
        except Exception as exc:  # noqa: BLE001
            return False, truncate_error_message(exc)

    def streams(self) -> list[Stream]:
        return [ArxivPapersStream(self._provider)]

    @classmethod
    def spec(cls) -> ConfigSpec:
        return build_arxiv_spec(cls.connector_type)

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        common = classify_common_errors(exc)
        if common is not None:
            return common
        if isinstance(exc, ArxivConfigError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.CONFIG_INVALID,
                message=truncate_error_message(exc),
            )
        if isinstance(exc, httpx.HTTPStatusError):
            return classify_http_status_error(exc, default_4xx=ConnectorErrorKind.CONFIG_INVALID)
        if isinstance(exc, httpx.HTTPError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.NETWORK,
                message=truncate_error_message(exc),
            )
        return ConnectorError.from_kind(
            ConnectorErrorKind.UNKNOWN,
            message=truncate_error_message(exc),
        )
