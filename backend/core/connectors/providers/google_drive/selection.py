"""Reading the folders and files a Drive connection was set to sync.

A connection names what it syncs by id: folders and files picked in the
connection's settings, or files turned on one by one by per-file settings.
Google answers a request for one of them with 404 when it is gone, 403 when
the login lost access to it, or the file itself marked as trashed. Each of
those is a chosen item this sync cannot read. It is recorded as skipped, so the
connection page and Run health name it while the rest still syncs, and the sync
fails when nothing chosen could be read. Reading nothing and calling it a
success left the connection's tables silently stale.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any, Optional

from googleapiclient.errors import HttpError

from backend.core.connectors.providers.google_drive.metadata import GOOGLE_FOLDER_MIME
from backend.core.connectors.sources.google_errors import (
    http_error_payload,
    is_google_rate_limited,
)
from backend.core.connectors.sources.skipped_items import (
    ConfiguredItemsUnreadable,
    SkippedItems,
    unopenable_reason,
)
from backend.core.storage.base import FileInfo

logger = logging.getLogger(__name__)

#: The fields for one file fetched by id, plus whether it is trashed.
FILE_FIELDS = "id, name, mimeType, size, modifiedTime, createdTime, md5Checksum, parents, trashed"

SKIPPED_FOLDER_KIND = "Google Drive folder"
SKIPPED_FILE_KIND = "Google Drive file"
#: Who the sentence names when Google cannot say which account is signed in.
UNKNOWN_LOGIN = "the signed-in Google account"


class DriveSelectionUnreadable(ConfiguredItemsUnreadable):
    """Every chosen folder and file was refused, so the sync read nothing."""


def refusal_status(exc: HttpError) -> int | None:
    """The status when Google refused one item as missing or not shared, else None.

    A 404 is a missing item. A 403 is an item the login cannot see, unless the
    body says the login hit a quota, which is retryable and never a skip.
    Every other status (401 sign-in lost, 429, 5xx) is not a refusal of the item.
    """
    status = getattr(exc.resp, "status", None)
    if status == 404:
        return 404
    if status == 403 and not is_google_rate_limited(http_error_payload(exc)):
        return 403
    return None  # mutation-gate: uncovered - equivalent, the function returns None anyway


def has_extension(info: FileInfo, extensions: Optional[list[str]]) -> bool:
    return not extensions or Path(info.name).suffix.lower() in extensions


class DriveSelectionMixin:
    """The chosen-items half of ``GoogleDriveStorageProvider``."""

    _folder_ids: list[str]
    _file_ids: list[str]
    _skipped_items: SkippedItems | None
    _chosen_names: dict[str, str] | None
    _saved_names: Callable[[list[str]], dict[str, str]] | None
    _last_refusal_status: int
    _login: str | None
    _refused: list[tuple[str, str, str]]

    _get_service: Callable[[], Any]
    _should_include: Callable[[dict], bool]
    _file_to_info: Callable[..., FileInfo]
    _raise_if_cancelled: Callable[[Optional[Callable[[], bool]]], None]
    _iter_folder_tree: Callable[..., AsyncIterator[FileInfo]]

    @property
    def has_selection(self) -> bool:
        """Whether specific folders or files were chosen."""
        return bool(self._folder_ids or self._file_ids)

    def set_saved_names(self, lookup: Callable[[list[str]], dict[str, str]]) -> None:
        """Where to find the name each chosen id was saved under, for skipped items.

        Google names nothing it refuses, so a skipped item is named from what
        Lodge already holds for it. Only called when something was skipped.
        """
        self._saved_names = lookup

    def _read_selected_file_sync(self, file_id: str) -> FileInfo | None:
        """One chosen file, or None when it is a folder, trashed, or excluded.

        A trashed file is recorded as skipped, the same as one Google refuses.
        """
        service = self._get_service()
        item = (
            service.files()
            .get(fileId=file_id, fields=FILE_FIELDS, supportsAllDrives=True)
            .execute()
        )
        name = item.get("name") if isinstance(item.get("name"), str) else ""
        if self._chosen_names is not None and name:
            self._chosen_names[file_id] = name
        if item.get("trashed"):
            self._record_skip(SKIPPED_FILE_KIND, file_id, 404, label=name)
            return None
        if item.get("mimeType") == GOOGLE_FOLDER_MIME:
            return None
        if not self._should_include(item):
            return None
        return self._file_to_info(item)

    async def _iter_selection(
        self,
        extensions: Optional[list[str]],
        *,
        should_cancel: Optional[Callable[[], bool]],
    ) -> AsyncIterator[FileInfo]:
        """Every file in the chosen folders, then each chosen file, once each."""
        seen: set[str] = set()
        for folder_id in self._folder_ids:
            if not await self._folder_is_readable(folder_id):
                continue
            async for file_info in self._iter_folder_tree(
                folder_id, extensions, should_cancel=should_cancel
            ):
                if file_info.path not in seen:
                    seen.add(file_info.path)
                    yield file_info
        for file_id in self._file_ids:
            self._raise_if_cancelled(should_cancel)
            try:
                selected_file = await asyncio.to_thread(self._read_selected_file_sync, file_id)
            except HttpError as exc:
                self._skip_refused_file(file_id, exc)
                continue
            if selected_file is None or selected_file.path in seen:
                continue
            if not has_extension(selected_file, extensions):
                continue
            seen.add(selected_file.path)
            yield selected_file
        await asyncio.to_thread(self._record_refused_sync)
        self._raise_if_selection_unreadable()

    def _read_folder_sync(self, folder_id: str) -> None:
        """Ask Google for one chosen folder, to learn whether this login can see it."""
        self._get_service().files().get(
            fileId=folder_id, fields="id", supportsAllDrives=True
        ).execute()

    async def _folder_is_readable(self, folder_id: str) -> bool:
        """Whether a chosen folder can be walked, recording it as skipped when not.

        Only a refusal of the folder itself skips it. Sign-in loss, rate limits,
        5xx, and network failures raise as they always did.
        """
        if self._skipped_items is None:
            return True
        try:
            await asyncio.to_thread(self._read_folder_sync, folder_id)
        except HttpError as exc:
            status = refusal_status(exc)
            if status is None:
                raise
            self._record_skip(SKIPPED_FOLDER_KIND, folder_id, status)
            return False
        return True

    def _skip_refused_file(self, file_id: str, exc: HttpError) -> None:
        """Record a chosen file Google refused as skipped, or re-raise any other failure."""
        status = refusal_status(exc)
        if self._skipped_items is None or status is None:
            raise exc
        self._record_skip(SKIPPED_FILE_KIND, file_id, status)

    def _record_skip(self, kind: str, item: str, status: int, *, label: str = "") -> None:
        """Note a refused item. It is named and recorded once the walk is done."""
        logger.warning("Google Drive refused %s %s with status %s", kind, item, status)
        self._last_refusal_status = status
        self._refused.append((kind, item, label))

    def _record_refused_sync(self) -> None:
        """Record every refused item, named the way its owner knows it.

        Runs once, after the walk, and only when something was refused: asking
        Google which account is signed in and reading saved names are both
        blocking calls a healthy sync never makes.
        """
        skipped = self._skipped_items
        if skipped is None or not self._refused:
            return
        login = self._signed_in_as()
        reason = unopenable_reason(login)
        named_login = "" if login == UNKNOWN_LOGIN else login
        unnamed = [item for _, item, label in self._refused if not label]
        names = self._saved_names_for(unnamed) if unnamed else {}
        for kind, item, label in self._refused:
            skipped.add(kind, item, reason, label=label or names.get(item, ""), login=named_login)
        self._refused.clear()

    def _saved_names_for(self, items: list[str]) -> dict[str, str]:
        if self._saved_names is None:
            return {}
        try:
            return self._saved_names(items)
        except Exception:
            logger.warning("Could not look up saved names of Drive items", exc_info=True)
            return {}

    def _signed_in_as(self) -> str:
        """The Google account this connection reads as, asked once per sync.

        Google's own answer, since the account a person connected can differ
        from their Lodge email. The account stays unnamed when Google will not
        say, rather than failing a sync that is already reporting a problem.
        """
        if self._login is None:
            try:
                about = self._get_service().about().get(fields="user(emailAddress)").execute()
                email = (about.get("user") or {}).get("emailAddress")
                self._login = email if isinstance(email, str) and email else UNKNOWN_LOGIN
            except Exception:
                logger.warning("Could not ask Google which account is signed in", exc_info=True)
                self._login = UNKNOWN_LOGIN
        return self._login

    def _raise_if_selection_unreadable(self) -> None:
        """Fail the sync when none of the chosen folders and files could be read."""
        skipped = self._skipped_items
        if skipped is not None and skipped.covers([*self._folder_ids, *self._file_ids]):
            raise DriveSelectionUnreadable(
                skipped.unopenable_summary(self._signed_in_as()),
                status_code=self._last_refusal_status,
            )
