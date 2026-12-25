"""Reusing the key saved on one connection for a new connection.

Both the connector API and the automation agent create connections this way,
so both go through the one set of checks here. The same-host rule below also
limits where a shared login's key may be sent at run time."""

from __future__ import annotations

import uuid
from typing import Any

from cryptography.fernet import InvalidToken
from fastapi import HTTPException
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.connectors.security.accounts import (
    denied,
    load_connector_credentials,
    require_within_selection,
)
from backend.core.connectors.security.grants import ConnectionAccess
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project

#: Scheme and normalized host (with any non-default port) a key is sent to.
Origin = tuple[str, str]

#: URL settings whose path picks the resource a key was shared for (an Epicor
#: query, an iCloud address book). Their host is checked and the whole URL
#: must still match.
_PATH_SELECTS_RESOURCE: dict[str, frozenset[str]] = {
    "epicor": frozenset({"baq_url"}),
    "icloud_contacts": frozenset({"addressbook_url"}),
}

#: Settings that may change along with the address on the same host. They
#: shape the request and read the response. None of them say where the key
#: goes or how it is attached, so the `auth_*` settings are not listed.
_FOLLOWS_THE_ADDRESS: dict[str, frozenset[str]] = {
    "http_dataset": frozenset(
        {
            "http_method",
            "request_body",
            "pagination",
            "parameter_sweep",
            "date_window",
            "data_format",
            "text_encoding",
            "csv_header_row",
            "records_path",
            "record_orientation",
            "flatten_columns",
            "row_filter",
            "archive_member",
            "source_row_number_column",
            "html_table_index",
            "snapshot_filename",
            "max_download_bytes",
            "request_profile",
            "primary_key",
        }
    ),
}


def key_url_fields(connector_type: str) -> tuple[str, ...]:
    """The config fields naming where a key-only connector sends its key.

    These are the top-level `format: uri` settings of a connector signed in
    with a key (HTTP Dataset's dataset URL, an API base URL). Sign-in
    connectors keep their own resource selection, so none apply to them.
    """
    from backend.core.connectors.sources import SourceRegistry
    from backend.core.connectors.sources.registry import SourceRegistryError

    try:
        spec = SourceRegistry.get(connector_type).spec()
    except SourceRegistryError:
        return ()
    if spec.supports_oauth:
        return ()
    return tuple(
        name
        for name, field in spec.config_schema.get("properties", {}).items()
        if isinstance(field, dict)
        and field.get("type") == "string"
        and field.get("format") == "uri"
    )


def host_scoped_fields(connector_type: str) -> frozenset[str]:
    """The settings a reused key may change while it stays on its saved host.

    These are the key URLs whose path is free, plus the request and response
    settings that go with a different endpoint. Every other setting still has
    to match what the key was saved or shared with.
    """
    urls = set(key_url_fields(connector_type)) - _PATH_SELECTS_RESOURCE.get(
        connector_type, frozenset()
    )
    if not urls:
        return frozenset()
    return frozenset(urls) | _FOLLOWS_THE_ADDRESS.get(connector_type, frozenset())


def key_origin(url: str) -> Origin:
    """`url`'s scheme and host, normalized the way connectors fetch it.

    Uses the canonical form HTTP Dataset fetches (`canonicalize_url`): host
    case, a trailing dot, IDNA spelling and a spelled-out default port do not
    change where the request goes, so they do not change the origin. Egress's
    `parse_target` normalizes the host only, not the port. Raises
    `UrlRejected` for a URL no connector would fetch, and for a host spelled
    with non-ASCII letters: IDNA versions disagree on some of those, so the
    host checked here could differ from the host a connector reaches.
    """
    from urllib.parse import urlsplit

    from backend.modules.web_corpus.url import UrlRejected, canonicalize_url

    try:
        hostname = urlsplit(url.strip()).hostname or ""
    except ValueError as exc:
        raise UrlRejected("URL could not be parsed") from exc
    if not hostname.isascii():
        raise UrlRejected("Spell the host in ASCII (its xn-- form)")
    canonical = canonicalize_url(url)
    return canonical.url.split(":", 1)[0], canonical.host


def _origin_label(origin: Origin) -> str:
    scheme, host = origin
    return host if scheme == "https" else f"{scheme}://{host}"


def _url_setting(connector_type: str, config: dict[str, Any], field: str) -> str | None:
    from backend.core.connectors.sources import SourceRegistry

    value = config.get(field)
    if value in (None, ""):
        properties = SourceRegistry.get(connector_type).spec().config_schema["properties"]
        value = properties[field].get("default")
    return value if isinstance(value, str) and value.strip() else None


def require_same_hosts(
    connector_type: str, saved_config: dict[str, Any], config: dict[str, Any]
) -> None:
    """Refuse `config` unless each key URL reaches the host `saved_config` uses.

    The path and query may differ, so one saved key can serve several
    endpoints of the same provider. Raises 403 with the host the key belongs to.
    """
    from backend.modules.web_corpus.url import UrlRejected

    for field in key_url_fields(connector_type):
        saved = _url_setting(connector_type, saved_config, field)
        wanted = _url_setting(connector_type, config, field)
        if saved is None and wanted is None:
            continue
        if saved is None:
            raise denied("This key can only be used with the address it was saved for.")
        try:
            saved_origin = key_origin(saved)
        except UrlRejected as exc:
            raise denied("This key can only be used with the address it was saved for.") from exc
        try:
            same = wanted is not None and key_origin(wanted) == saved_origin
        except UrlRejected:
            same = False
        if not same:
            raise denied(f"This key can only be used with {_origin_label(saved_origin)}.")


def reuse_saved_key(
    session: Session,
    *,
    project: Project,
    source_id: uuid.UUID,
    connector_type: str,
    user: AuthUser,
    config: dict[str, Any],
) -> tuple[dict[str, Any], ConnectorAccount | None]:
    """The credentials and shared login of `source_id`, once the caller may reuse them.

    The source must be in `project`, of `connector_type`, and readable by
    `user`, and the new config must send the key to the same host. Refusals
    never include the key. A missing source, one in another project, and one
    the caller cannot read all answer the same 404, so the answer does not
    reveal which connections exist.
    """
    from backend.core.auth.asset_capability import verify_project_capability

    source = session.get(ConnectorConfig, source_id)
    if source is None or source.project_id != project.id or source.tenant_id != project.tenant_id:
        raise HTTPException(status_code=404, detail="Credential source connector not found")
    # Writing content or managing automations does not imply reading
    # connections: a caller who cannot list this connector cannot borrow its key.
    verify_project_capability(
        session,
        project.id,
        user,
        "connector.read",
        detail="Credential source connector not found",
    )
    if source.connector_type != connector_type:
        raise HTTPException(
            status_code=400,
            detail="Credential source connector type must match connector_type",
        )
    if source.account_id is None and key_url_fields(connector_type):
        # A key held on the connection itself has no login scope, so the
        # connection it was saved on is the limit: the same host, and the
        # same way of attaching the key. A shared login applies the same rule
        # through its resource check when its credentials load.
        require_within_selection(connector_type, source.config_json or {}, config)
    try:
        credentials = load_connector_credentials(
            session, source, actor_id=user.user_id, config=config
        )
    except InvalidToken as exc:
        raise HTTPException(
            status_code=400,
            # Kept word for word: the frontend catalogs translate this message.
            detail=(
                "Credential source connector cannot be decrypted; rotate its "
                "credentials before reusing it"
            ),
        ) from exc
    account = session.get(ConnectorAccount, source.account_id) if source.account_id else None
    return credentials, account


def require_access_within_project(project: Project, access: ConnectionAccess) -> None:
    """Refuse sharing a copied project key beyond the project it was saved in.

    Reading a project's connections lets someone use a key saved there. It
    does not let them hand that key to the whole organization or to other
    projects.
    """
    if access.audience == "tenant" or any(pid != project.id for pid in access.project_ids):
        raise denied("A key saved in this project can only be shared within this project.")
