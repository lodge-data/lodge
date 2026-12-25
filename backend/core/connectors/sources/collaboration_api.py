"""Shared validation and cancellable throttling for collaboration API sources."""

import asyncio
import re
from typing import Any, Callable

from backend.core.connectors.sources.manufacturing_api import (
    ManufacturingApiError,
    ManufacturingTableSource,
    required_text,
)
from backend.core.connectors.sources.spec import SECRET_MARKER, ConfigSpec, SetupGuide


def identifiers(config: dict, key: str, pattern: str) -> list[str]:
    values = config.get(key)
    if (
        not isinstance(values, list)
        or not values
        or len(values) > 100
        or any(not isinstance(v, str) or not re.fullmatch(pattern, v) for v in values)
        or len(set(values)) != len(values)
    ):
        raise ValueError(f"{key} must contain 1–100 unique valid identifiers")
    return values


def object_rows(payload: dict, key: str) -> list[dict]:
    rows = payload.get(key)
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ManufacturingApiError(f"API response must contain an object array: {key}")
    return rows


def continuation(value: Any, seen: set[str]) -> str:
    if not isinstance(value, str) or not value or value in seen:
        raise ManufacturingApiError("API returned an invalid or repeated pagination token")
    seen.add(value)
    return value


def with_context(row: dict, **context: Any) -> dict:
    if row.keys() & context.keys():
        raise ManufacturingApiError("API field collides with connector context")
    return {**row, **context}


def collaboration_spec(
    connector_type: str,
    name: str,
    docs: str,
    properties: dict,
    required: list[str],
    credentials: dict | None = None,
    setup_guide: SetupGuide | None = None,
    *,
    oauth: bool = False,
) -> ConfigSpec:
    return ConfigSpec(
        # With ``oauth`` people sign in with the provider; the key form stays
        # for organizations that have not set up that sign-in.
        supports_oauth=oauth,
        api_key_alternative=oauth,
        connector_type=connector_type,
        display_name=name,
        documentation_url=docs,
        config_schema={"type": "object", "required": required, "properties": properties},
        credentials_schema=credentials
        or {
            "type": "object",
            "required": ["access_token"],
            "properties": {
                "access_token": {
                    "type": "string",
                    "format": "password",
                    SECRET_MARKER: True,
                    "title": "Access token",
                }
            },
        },
        features={
            "supports_incremental": False,
            "trigger_modes": ["scheduled", "manual"],
            "default_sync_interval_minutes": 60,
            "minimum_sync_interval_minutes": 5,
        },
        setup_guide=setup_guide,
    )


class CollaborationSource(ManufacturingTableSource):
    """Reuse governed keyed table writes; wait through transient provider throttles."""

    STREAM_NAME: str

    def __init__(self, credentials: dict, config: dict):
        super().__init__(credentials, config)
        if config.get("webhook_enabled"):
            raise ValueError("This connector supports manual and scheduled reads only")
        self._progress: Callable[[dict[str, Any]], None] | None = None

    def set_progress_reporter(self, reporter):
        self._progress = reporter

    async def get(self, url: str) -> dict:
        for attempt in range(6):
            self.api.check_cancelled()
            try:
                payload = await asyncio.to_thread(self.api.get, url)
                if not isinstance(payload, dict):
                    raise ManufacturingApiError("API response must be an object")
                return payload
            except ManufacturingApiError as exc:
                if exc.status != 429 or attempt == 5:
                    raise
                remaining = exc.retry_after if exc.retry_after is not None else 60
                if self._progress:
                    self._progress({"phase": "rate_limited", "retry_after_seconds": remaining})
                while remaining > 0:
                    self.api.check_cancelled()
                    step = min(remaining, 1)
                    await asyncio.sleep(step)
                    remaining -= step
        raise AssertionError("unreachable")

    @classmethod
    def predict_table_names(cls, config: dict) -> list[str]:
        return [f"{cls.spec().display_name} {cls.STREAM_NAME}"]

    def keys(self, name: str) -> list[str]:
        return ["id"]

    def check_connection(self) -> tuple[bool, str | None]:
        try:
            self.check_access()
            return True, None
        except (ManufacturingApiError, ValueError) as exc:
            return False, str(exc)

    def check_access(self) -> None:
        raise NotImplementedError


__all__ = ["CollaborationSource", "required_text"]


def bind_refreshing_bearer(source, api, session_factory, connector) -> None:
    """Read the token fresh before each request so a sign-in that renews hourly
    (Asana, Jira, Dropbox Sign) stays valid through a long sync. A pasted key
    reads back unchanged."""
    from backend.core.connectors.oauth.account_tokens import credential_reader

    read = credential_reader(session_factory, connector, source.credentials, source.config)
    if source.credentials.get("access_token"):
        api.auth = lambda: {"Authorization": "Bearer " + required_text(read(), "access_token")}
