"""Read a SysML v2 JSON export from an uploaded project file."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from sqlmodel import Session, col, select

from backend.core.connectors.sources.sysml_v2.api import SysmlDataError
from backend.core.connectors.sources.sysml_v2.config import SysmlConfigError
from backend.models.file_asset import FileAsset
from backend.modules.object_storage import get_object_storage, project_storage_scope

if TYPE_CHECKING:
    from backend.models.connectors.configs import ConnectorConfig

#: Largest export read into memory. A larger file is refused with an error;
#: it is never read partially.
MAX_FILE_BYTES = 256 * 1024 * 1024


@dataclass(frozen=True)
class LoadedFile:
    items: list[Any]
    filename: str
    content_hash: str


def parse_export(data: bytes) -> list[Any]:
    """The element array of an export: a JSON array, or an object holding ``elements``."""

    try:
        payload = json.loads(data)
    except ValueError as exc:
        raise SysmlDataError(f"file is not valid JSON: {exc}") from exc
    if isinstance(payload, dict) and isinstance(payload.get("elements"), list):
        payload = payload["elements"]
    if not isinstance(payload, list):
        raise SysmlDataError(
            "file must be a JSON array of SysML v2 elements, as exported by the API or "
            "the pilot implementation"
        )
    return payload


def load_file(
    session_factory: Callable[[], Session],
    connector: ConnectorConfig,
    asset_id: uuid.UUID,
) -> LoadedFile:
    """Read the uploaded file ``asset_id`` from the connector's own project."""

    with session_factory() as session:
        asset = session.exec(
            select(FileAsset).where(
                FileAsset.id == asset_id,
                FileAsset.project_id == connector.project_id,
                col(FileAsset.deleted_at).is_(None),
            )
        ).first()
        if asset is None:
            raise SysmlConfigError(
                "file_asset_id does not name a file in this project; upload the SysML v2 "
                "JSON export to the project first"
            )
        if asset.size_bytes > MAX_FILE_BYTES:
            raise SysmlDataError(
                f"{asset.filename} is {asset.size_bytes} bytes; the limit is {MAX_FILE_BYTES}"
            )
        blob_key, tenant_id, filename = asset.blob_key, asset.tenant_id, asset.filename
    with project_storage_scope(tenant_id, connector.project_id):
        data = get_object_storage().get(blob_key)
    return LoadedFile(
        items=parse_export(data),
        filename=filename,
        content_hash=hashlib.sha256(data).hexdigest(),
    )


__all__ = ["MAX_FILE_BYTES", "LoadedFile", "load_file", "parse_export"]
