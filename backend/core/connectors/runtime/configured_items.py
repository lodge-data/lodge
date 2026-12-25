"""Naming the items a file connection is set to read when the provider loses them.

A provider names nothing it refuses, and settings often store items by id
alone. These helpers name a lost item the way its owner knows it, from what
Lodge already holds for it, and name the login that lost it. They also hold
the check every file connection's sync runs after listing: a connection whose
per-file settings are the whole of what it syncs must find those files, or
say which ones it lost instead of finishing green with nothing read.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from typing import Any

import sqlalchemy as sa
from sqlmodel import col

from backend.core.connectors.sources.skipped_items import (
    SKIPPED_ITEMS_KEY,
    ConfiguredItemsUnreadable,
    unopenable_reason,
)
from backend.core.ingestion.categories import override_only_sources

logger = logging.getLogger(__name__)

SKIPPED_FILE_KIND = "file"
#: Who the sentence names when the connection records no login.
UNKNOWN_LOGIN = "this connection's login"


def _summary_names(connector: Any) -> dict[str, str]:
    """Names the connection's last sync recorded, for read and for skipped items."""
    summary = connector.last_sync_summary if isinstance(connector.last_sync_summary, dict) else {}
    names: dict[str, str] = {}
    for entry in summary.get(SKIPPED_ITEMS_KEY) or []:
        if isinstance(entry, dict) and entry.get("item") and entry.get("label"):
            names[str(entry["item"])] = str(entry["label"])
    chosen = summary.get("chosen_names")
    if isinstance(chosen, dict):
        names.update({str(key): str(value) for key, value in chosen.items() if value})
    return names


def saved_item_names(session: Any, connector: Any, items: Iterable[str]) -> dict[str, str]:
    """The name each item id was last saved under, for the ids Lodge knows a name for.

    Read from the connection's last sync summary, then the documents and tables
    it made from each item. A sheet's tables are saved as ``file.xlsx#Tab``, so
    the part before ``#`` is the file's name.
    """
    from backend.models.documents.documents import Document
    from backend.models.tables.data_tables import DataTable

    wanted = sorted(set(items))
    if not wanted:  # mutation-gate: uncovered - equivalent, nothing asked finds nothing
        return {}
    known = _summary_names(connector)
    names = {item: known[item] for item in wanted if item in known}
    missing = [item for item in wanted if item not in names]
    if missing:
        documents = session.execute(
            sa.select(col(Document.source_path), col(Document.title)).where(
                col(Document.connector_config_id) == connector.id,
                col(Document.source_path).in_(missing),
            )
        )
        for source_path, title in documents:
            if title:
                names.setdefault(source_path, title)
    missing = [item for item in wanted if item not in names]
    if missing:
        tables = session.execute(
            sa.select(col(DataTable.source_path), col(DataTable.source_filename)).where(
                col(DataTable.connector_config_id) == connector.id,
                sa.or_(
                    *(
                        col(DataTable.source_path).startswith(f"{item}#", autoescape=True)
                        for item in missing
                    )
                ),
            )
        )
        for source_path, source_filename in tables:
            item = str(source_path).split("#", 1)[0]
            name = str(source_filename or "").split("#", 1)[0]
            if item in missing and name:
                names.setdefault(item, name)
    return names


def connection_login(session: Any, connector: Any) -> str:
    """The account this connection reads as.

    The provider's own name for it when Lodge has learned one, since the
    account a person signed in with can differ from their Lodge email.
    Otherwise the email of the saved login's owner, or of whoever saved a key
    held on the connection itself. Unnamed when none of those is recorded.
    """
    from backend.models.access.users import User
    from backend.models.connectors.accounts import ConnectorAccount

    owner_id = connector.credentials_saved_by
    provider_login = getattr(connector, "provider_login", None)
    if connector.account_id is not None:
        owner_id, provider_login = session.execute(
            sa.select(
                col(ConnectorAccount.owner_user_id), col(ConnectorAccount.provider_login)
            ).where(col(ConnectorAccount.id) == connector.account_id)
        ).one_or_none() or (None, None)
    if provider_login:
        return provider_login
    if owner_id is None:
        return UNKNOWN_LOGIN
    email = session.execute(
        sa.select(col(User.email)).where(col(User.id) == owner_id)
    ).scalar_one_or_none()
    return email or UNKNOWN_LOGIN


def fail_if_override_files_unlisted(
    source: Any,
    connector: Any,
    session_factory: Callable[[], Any],
    listed_paths: Iterable[str],
) -> None:
    """Record each override-only file the listing did not return, and fail when none were.

    Runs after a file connection's listing is complete. A connection whose
    per-file settings turn on only certain files syncs nothing else, so a
    listing without one of them means the login lost it. The file is recorded
    as skipped, which keeps every document the connection already made, and
    the sync fails when it found none of them. A file the source already
    recorded as skipped is not recorded twice.
    """
    wanted = override_only_sources(connector.config_json)
    if not wanted:  # mutation-gate: uncovered - equivalent, skips building the listed set
        return
    listed = {str(path).strip().strip("/") for path in listed_paths}
    skipped = source.skipped_items
    lost = [item for item in wanted if item not in listed and item not in skipped]
    if not lost:
        return
    with session_factory() as session:
        login = connection_login(session, connector)
        names = saved_item_names(session, connector, lost)
    for item in lost:
        logger.warning("Connection %s no longer lists its chosen file %s", connector.id, item)
        skipped.add(
            SKIPPED_FILE_KIND,
            item,
            unopenable_reason(login),
            label=names.get(item, ""),
            login="" if login == UNKNOWN_LOGIN else login,
        )
    if skipped.covers(wanted):
        raise ConfiguredItemsUnreadable(skipped.unopenable_summary(login))
