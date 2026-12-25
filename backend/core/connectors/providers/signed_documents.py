"""Completed e-signature documents kept once as project files, and lossless rows."""

from __future__ import annotations

import json
import re
from typing import Any, Callable

from sqlmodel import Session, col, select

from backend.core.files.persistence import create_file_asset
from backend.models.file_asset import FileAsset


def flat_row(record: dict[str, Any], **extra: Any) -> dict[str, Any]:
    """One table row per provider record; nested values kept as complete JSON text."""
    row = {
        key: json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else value
        for key, value in record.items()
    }
    row.update(extra)
    return row


def stored_documents(
    session_factory: Callable[[], Session], connector: Any, record_ids: list[str]
) -> dict[str, str]:
    """Signed record ID -> file ID for completed documents this connection already kept."""
    if not record_ids:
        return {}
    metadata = col(FileAsset.extra_metadata)
    with session_factory() as session:
        rows = session.exec(
            select(FileAsset.id, metadata["signed_record_id"].astext)
            .where(
                col(FileAsset.project_id) == connector.project_id,
                metadata["connector_config_id"].astext == str(connector.id),
                metadata["signed_record_id"].astext.in_(record_ids),
                col(FileAsset.deleted_at).is_(None),
            )
            .order_by(col(FileAsset.created_at))
        ).all()
    found: dict[str, str] = {}
    for file_id, record_id in rows:
        found.setdefault(str(record_id), str(file_id))
    return found


def store_signed_pdf(
    session_factory: Callable[[], Session],
    connector: Any,
    *,
    provider: str,
    record_id: str,
    title: str,
    data: bytes,
) -> str:
    safe_title = re.sub(r"[^\w .()-]+", " ", title).strip()[:200] or record_id
    with session_factory() as session:
        asset = create_file_asset(
            session,
            project_id=connector.project_id,
            tenant_id=connector.tenant_id,
            created_by=None,
            data=data,
            filename=f"{safe_title}.pdf",
            content_type="application/pdf",
            name=f"{safe_title} (signed)",
            metadata={
                "connector_config_id": str(connector.id),
                "provider": provider,
                "signed_record_id": record_id,
            },
        )
        session.commit()
        return str(asset.id)
