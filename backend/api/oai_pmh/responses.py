"""Response helpers for the OAI-PMH route."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from fastapi.responses import Response
from sqlmodel import col, select

from backend.models.publishing import PublishedDataset


def xml_response(body: str, *, status_code: int = 200) -> Response:
    """Wrap a body in an ``application/xml`` response."""
    return Response(
        content=body,
        media_type="application/xml; charset=utf-8",
        status_code=status_code,
    )


def earliest_datestamp(session: Any, *, tenant_id: Optional[Any]) -> datetime:
    """Find the oldest harvestable publication's created_at."""
    stmt = (
        select(PublishedDataset.created_at)
        .where(PublishedDataset.visibility == "org")
        .where(col(PublishedDataset.archived_at).is_(None))
    )
    if tenant_id is None:
        stmt = stmt.where(col(PublishedDataset.tenant_id).is_(None))
    else:
        stmt = stmt.where(PublishedDataset.tenant_id == tenant_id)
    stmt = stmt.order_by(col(PublishedDataset.created_at).asc()).limit(1)
    row = session.scalar(stmt)
    if row is None:
        return datetime(1970, 1, 1, tzinfo=timezone.utc)
    if row.tzinfo is None:
        row = row.replace(tzinfo=timezone.utc)
    return row


def make_request_args(verb: str, raw_query: dict[str, Any]) -> dict[str, str]:
    """Build sanitized request args echoed in the OAI-PMH envelope."""
    out: dict[str, str] = {"verb": verb}
    for key, value in raw_query.items():
        if isinstance(value, str):
            out[key] = value[:256]
    return out


__all__ = ["earliest_datestamp", "make_request_args", "xml_response"]
