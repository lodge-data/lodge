"""The chain of Drive folders above a folder, outermost first."""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


def folder_ancestry_sync(service: Any, folder_id: str) -> list[dict[str, str]]:
    """``folder_id`` and each folder above it, as ``{"id", "name"}``, from the top down.

    Stops at the drive root, at a folder seen twice, or at a folder this login
    cannot read.
    """
    seen: set[str] = set()
    chain: list[dict[str, str]] = []
    current_id: str | None = folder_id
    while current_id and current_id != "root" and current_id not in seen:
        seen.add(current_id)
        try:
            meta = (
                service.files()
                .get(
                    fileId=current_id,
                    fields="id,name,parents",
                    supportsAllDrives=True,
                )
                .execute()
            )
        except Exception:
            logger.warning(
                "Could not resolve Google Drive folder ancestry for %s",
                current_id,
                exc_info=True,
            )
            break
        chain.append(
            {
                "id": str(meta.get("id") or current_id),
                "name": str(meta.get("name") or current_id),
            }
        )
        parents = list(meta.get("parents") or [])
        current_id = parents[0] if parents else None

    return list(reversed(chain))
