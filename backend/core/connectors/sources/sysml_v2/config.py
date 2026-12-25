"""Config parsing and validation for the SysML v2 connector."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import Any, Optional
from urllib.parse import urlsplit

from backend.core.connectors.sources.config_coerce import coerce_int

DEFAULT_PAGE_SIZE = 1000
MAX_PAGE_SIZE = 10_000
_PATH_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


class SysmlConfigError(ValueError):
    """A ``config`` value this connector cannot act on."""


@dataclass(frozen=True)
class SysmlConfig:
    base_url: Optional[str]
    project_id: Optional[str]
    commit_id: Optional[str]
    branch_id: Optional[str]
    file_asset_id: Optional[uuid.UUID]
    page_size: int
    bearer_token: Optional[str]

    @property
    def is_file(self) -> bool:
        return self.file_asset_id is not None


def _optional_text(config: dict[str, Any], key: str) -> Optional[str]:
    value = config.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise SysmlConfigError(f"{key} must be a string")
    value = value.strip()
    return value or None


def _path_id(config: dict[str, Any], key: str) -> Optional[str]:
    value = _optional_text(config, key)
    if value is not None and not _PATH_ID.fullmatch(value):
        raise SysmlConfigError(
            f"{key} must be an identifier (letters, digits, '.', '_', '-'), not {value!r}"
        )
    return value


def _base_url(config: dict[str, Any]) -> Optional[str]:
    value = _optional_text(config, "base_url")
    if value is None:
        return None
    try:
        parts = urlsplit(value)
        hostname = parts.hostname
    except ValueError as exc:
        raise SysmlConfigError(f"base_url is not a valid URL: {exc}") from exc
    if parts.scheme.lower() not in ("http", "https") or not hostname:
        raise SysmlConfigError("base_url must be an http(s) URL with a host")
    if parts.username is not None or parts.password is not None:
        raise SysmlConfigError(
            "base_url must not contain credentials; put the token in bearer_token"
        )
    if parts.query or parts.fragment:
        raise SysmlConfigError("base_url must not carry a query string or fragment")
    return value.rstrip("/")


def _page_size(config: dict[str, Any]) -> int:
    return coerce_int(
        config.get("page_size"),
        field="page_size",
        default=DEFAULT_PAGE_SIZE,
        minimum=1,
        maximum=MAX_PAGE_SIZE,
        error_class=SysmlConfigError,
    )


def _file_asset_id(config: dict[str, Any]) -> Optional[uuid.UUID]:
    value = _optional_text(config, "file_asset_id")
    if value is None:
        return None
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise SysmlConfigError("file_asset_id must be the id of an uploaded project file") from exc


def parse_config(config: dict[str, Any], credentials: dict[str, Any]) -> SysmlConfig:
    """Validate ``config`` and ``credentials``; exactly one source mode is allowed."""

    base_url = _base_url(config)
    project_id = _path_id(config, "project_id")
    commit_id = _path_id(config, "commit_id")
    branch_id = _path_id(config, "branch_id")
    file_asset_id = _file_asset_id(config)
    page_size = _page_size(config)

    if base_url is None and file_asset_id is None:
        raise SysmlConfigError(
            "choose a source: base_url and project_id for a SysML v2 API server, "
            "or file_asset_id for an uploaded SysML v2 JSON file"
        )
    if base_url is not None and file_asset_id is not None:
        raise SysmlConfigError(
            "base_url and file_asset_id are mutually exclusive; configure one connector per source"
        )
    if base_url is not None:
        if project_id is None:
            raise SysmlConfigError("project_id is required with base_url")
        if commit_id is not None and branch_id is not None:
            raise SysmlConfigError("set commit_id or branch_id, not both")
    else:
        stray = [
            key
            for key, value in (
                ("project_id", project_id),
                ("commit_id", commit_id),
                ("branch_id", branch_id),
            )
            if value is not None
        ]
        if stray:
            raise SysmlConfigError(f"{', '.join(stray)} only apply with base_url")

    token = credentials.get("bearer_token") if isinstance(credentials, dict) else None
    if token is not None and not isinstance(token, str):
        raise SysmlConfigError("bearer_token must be a string")
    token = (token or "").strip() or None
    return SysmlConfig(
        base_url=base_url,
        project_id=project_id,
        commit_id=commit_id,
        branch_id=branch_id,
        file_asset_id=file_asset_id,
        page_size=page_size,
        bearer_token=token if base_url is not None else None,
    )


__all__ = ["DEFAULT_PAGE_SIZE", "MAX_PAGE_SIZE", "SysmlConfig", "SysmlConfigError", "parse_config"]
