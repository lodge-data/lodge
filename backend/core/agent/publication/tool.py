"""Agent query tool for frozen publication snapshots."""

from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import and_, or_
from sqlmodel import col, select

from backend.core.agent._source_refs import source_ref
from backend.core.agent.contracts import Tool
from backend.models.publishing import PublicationSourceType, PublishedDataset

_MAX_LIST_LIMIT = 50
_MAX_TEXT_EXCERPT_CHARS = 6_000


def _normalize(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip().lower())


def _truncate(value: object, max_chars: int) -> str:
    text = str(value or "")
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 1].rstrip() + "…"


def _source_ref(row: PublishedDataset, *, action: str) -> dict[str, Any]:
    return source_ref(
        kind="published_dataset",
        asset_id=row.id,
        locator={"source_type": row.source_type, "action": action},
        label=row.label,
        edge_type="cites",
    )


def _duplicate_key(row: PublishedDataset) -> tuple[str, str, str | None]:
    return (
        row.label,
        row.source_type,
        str(row.source_id) if row.source_id else None,
    )


class QueryPublicationsTool(Tool):
    """Read-only access to frozen published artifacts."""

    def __init__(
        self,
        session_factory,
        project_id: uuid.UUID,
        user_id: uuid.UUID | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._project_id = project_id
        self._user_id = user_id

    def name(self) -> str:
        return "query_publications"

    def is_read_only(self) -> bool:
        return True

    def requires_source_refs(self) -> bool:
        return True

    def search_hint(self) -> str | None:
        return "List, search, and read frozen published snapshots by label or source."

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": (
                "Read-only access to frozen publication snapshots. Use this first "
                "when a user asks about published artifacts, publication labels, "
                "snapshots, report publications, dashboard publications, or what "
                "was frozen at publish time. Actions: 'list', 'search', 'read'."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["list", "search", "read"],
                    },
                    "query": {
                        "type": "string",
                        "description": "Publication label/source-name search text.",
                    },
                    "publication_id": {
                        "type": "string",
                        "description": "Publication UUID for read.",
                    },
                    "source_type": {
                        "type": "string",
                        "enum": [
                            "network",
                            "document_workspace",
                            "spreadsheet",
                            "transform",
                        ],
                        "description": (
                            "Optional source-type filter for list, or ranking preference "
                            "for search. Search still checks all visible publications so "
                            "an exact label is not hidden by a guessed source type."
                        ),
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Max publications to return (default 20, max 50).",
                    },
                },
                "required": ["action"],
            },
        }

    async def execute(self, tool_input: dict) -> Any:
        import asyncio

        try:
            return await asyncio.to_thread(self._execute_sync, tool_input)
        except Exception as err:
            return {"error": str(err)}

    def _execute_sync(self, tool_input: dict) -> dict[str, Any]:
        action = str(tool_input.get("action") or "").strip().lower()
        if action == "list":
            return self._list(tool_input)
        if action == "search":
            return self._search(tool_input)
        if action == "read":
            return self._read(tool_input)
        return {"error": f"unknown action: {action!r}"}

    def _list(self, tool_input: dict) -> dict[str, Any]:
        source_type = self._source_type(tool_input)
        limit = self._limit(tool_input)
        with self._session_factory() as session:
            rows = self._visible_publications(session, source_type=source_type)[:limit]
        return self._table_result(rows, action="list", query=None)

    def _search(self, tool_input: dict) -> dict[str, Any]:
        query = str(tool_input.get("query") or "").strip()
        if not query:
            return {"error": "query is required for search"}
        preferred_source_type = self._source_type(tool_input)
        limit = self._limit(tool_input)
        normalized_query = _normalize(query)
        with self._session_factory() as session:
            rows = self._visible_publications(session, source_type=None)
        scored = [
            (score, row)
            for row in rows
            if (
                score := self._match_score(
                    row,
                    normalized_query,
                    preferred_source_type=preferred_source_type,
                )
            )
            > 0
        ]
        scored.sort(key=lambda item: (item[0], item[1].created_at), reverse=True)
        if scored and scored[0][0] >= 500:
            scored = [item for item in scored if item[0] >= 500]
        return self._table_result(
            [row for _, row in scored[:limit]],
            action="search",
            query=query,
        )

    def _read(self, tool_input: dict) -> dict[str, Any]:
        raw_id = tool_input.get("publication_id")
        if not raw_id:
            return {"error": "publication_id is required for read"}
        try:
            publication_id = uuid.UUID(str(raw_id))
        except (TypeError, ValueError):
            return {"error": f"publication_id is not a valid uuid: {raw_id!r}"}

        with self._session_factory() as session:
            row = session.get(PublishedDataset, publication_id)
            if row is None or row.project_id != self._project_id or not self._is_visible(row):
                return {"error": "Publication not found"}
            detail = self._detail(row)
        return {
            "render_hint": "publication_detail",
            "row_count": 1,
            "rows": [detail["summary"]],
            "publication": detail,
            "source_refs": [_source_ref(row, action="read")],
            "_llm_summary": self._llm_detail_summary(detail),
        }

    def _visible_publications(
        self,
        session,
        *,
        source_type: PublicationSourceType | None,
    ) -> list[PublishedDataset]:
        stmt = select(PublishedDataset).where(PublishedDataset.project_id == self._project_id)
        if source_type is not None:
            stmt = stmt.where(PublishedDataset.source_type == source_type)
        if self._user_id is None:
            stmt = stmt.where(col(PublishedDataset.visibility) == "org")
        else:
            stmt = stmt.where(
                or_(
                    col(PublishedDataset.visibility) == "org",
                    and_(
                        col(PublishedDataset.visibility) == "personal",
                        col(PublishedDataset.published_by) == self._user_id,
                    ),
                )
            )
        return list(session.exec(stmt.order_by(col(PublishedDataset.created_at).desc())).all())

    def _is_visible(self, row: PublishedDataset) -> bool:
        return row.visibility == "org" or (
            self._user_id is not None
            and row.visibility == "personal"
            and row.published_by == self._user_id
        )

    def _table_result(
        self,
        rows: list[PublishedDataset],
        *,
        action: str,
        query: str | None,
    ) -> dict[str, Any]:
        summaries = [self._summary(row, action=action) for row in rows]
        duplicate_groups = self._duplicate_groups(rows)
        return {
            "render_hint": "table",
            "columns": [
                "id",
                "label",
                "source_type",
                "source_name",
                "description",
                "published_at",
            ],
            "rows": summaries,
            "row_count": len(summaries),
            "query": query,
            "duplicate_groups": duplicate_groups,
            "source_refs": [_source_ref(row, action=action) for row in rows],
            "_llm_summary": self._llm_list_summary(
                summaries,
                query=query,
                duplicate_groups=duplicate_groups,
            ),
        }

    def _duplicate_groups(self, rows: list[PublishedDataset]) -> list[dict[str, Any]]:
        grouped: dict[tuple[str, str, str | None], list[PublishedDataset]] = {}
        for row in rows:
            grouped.setdefault(_duplicate_key(row), []).append(row)
        out: list[dict[str, Any]] = []
        for (label, source_type, source_id), group_rows in grouped.items():
            if len(group_rows) <= 1:
                continue
            ordered = sorted(group_rows, key=lambda row: row.created_at, reverse=True)
            out.append(
                {
                    "label": label,
                    "source_type": source_type,
                    "source_id": source_id,
                    "count": len(ordered),
                    "latest_publication_id": str(ordered[0].id),
                    "publication_ids": [str(row.id) for row in ordered],
                }
            )
        return out

    def _summary(self, row: PublishedDataset, *, action: str) -> dict[str, Any]:
        return {
            "id": str(row.id),
            "label": row.label,
            "source_type": row.source_type,
            "source_name": row.source_name_at_publish,
            "description": row.description,
            "visibility": row.visibility,
            "published_at": row.created_at.isoformat() if row.created_at else None,
            "payload_summary": self._payload_summary(row.payload or {}, row.source_type),
            "source_refs": [_source_ref(row, action=action)],
        }

    def _detail(self, row: PublishedDataset) -> dict[str, Any]:
        payload = row.payload or {}
        summary = self._summary(row, action="read")
        detail: dict[str, Any] = {
            "summary": summary,
            "payload_keys": sorted(payload.keys()),
            "payload_summary": self._payload_summary(payload, row.source_type),
        }
        if row.source_type == "document_workspace":
            text = str(payload.get("materialized_text") or "")
            detail["document_workspace"] = {
                "name": payload.get("name"),
                "content_format": payload.get("content_format"),
                "source_document_id": payload.get("source_document_id"),
                "materialized_text_chars": len(text),
                "materialized_text_excerpt": _truncate(text, _MAX_TEXT_EXCERPT_CHARS),
            }
        else:
            detail["payload_excerpt"] = _truncate(payload, _MAX_TEXT_EXCERPT_CHARS)
        return detail

    def _payload_summary(self, payload: dict[str, Any], source_type: str) -> dict[str, Any]:
        if source_type == "document_workspace":
            text = str(payload.get("materialized_text") or "")
            return {
                "name": payload.get("name"),
                "content_format": payload.get("content_format"),
                "materialized_text_chars": len(text),
                "text_preview": _truncate(text, 500),
            }
        return {"keys": sorted(payload.keys())[:30]}

    def _match_score(
        self,
        row: PublishedDataset,
        query: str,
        *,
        preferred_source_type: PublicationSourceType | None = None,
    ) -> int:
        fields = {
            "label": _normalize(row.label),
            "source_name": _normalize(row.source_name_at_publish),
            "description": _normalize(row.description),
            "source_type": _normalize(row.source_type),
            "payload": _normalize(self._payload_summary(row.payload or {}, row.source_type)),
        }
        if query == fields["label"]:
            return 1000
        if query == fields["source_name"]:
            return 900
        score = 0
        if query in fields["label"]:
            score += 500
        if query in fields["source_name"]:
            score += 400
        if query in fields["description"]:
            score += 200
        if query in fields["payload"]:
            score += 100
        tokens = [token for token in re.split(r"[^a-z0-9]+", query) if len(token) >= 3]
        haystack = " ".join(fields.values())
        overlap = sum(1 for token in tokens if token in haystack)
        min_overlap = 1 if len(tokens) <= 2 else max(2, (len(tokens) + 1) // 2)
        if overlap >= min_overlap:
            score += overlap * 10
        if preferred_source_type is not None and row.source_type == preferred_source_type:
            score += 25
        return score

    def _limit(self, tool_input: dict) -> int:
        try:
            raw = int(tool_input.get("limit") or 20)
        except (TypeError, ValueError):
            raw = 20
        return max(1, min(raw, _MAX_LIST_LIMIT))

    def _source_type(self, tool_input: dict) -> PublicationSourceType | None:
        raw = tool_input.get("source_type")
        if raw is None or raw == "":
            return None
        allowed = set(PublicationSourceType.__args__)  # type: ignore[attr-defined]
        if raw not in allowed:
            raise ValueError(f"unsupported source_type: {raw!r}")
        return raw

    def _llm_list_summary(
        self,
        rows: list[dict[str, Any]],
        *,
        query: str | None,
        duplicate_groups: list[dict[str, Any]],
    ) -> str:
        heading = (
            f"Found {len(rows)} publication(s) matching {query!r}."
            if query
            else f"Found {len(rows)} visible publication(s)."
        )
        lines = [heading]
        for row in rows[:20]:
            lines.append(
                "- {label} ({source_type}, id={id}, source={source_name}): {description}".format(
                    label=row["label"],
                    source_type=row["source_type"],
                    id=row["id"],
                    source_name=row["source_name"],
                    description=row.get("description") or "no description",
                )
            )
        if duplicate_groups:
            lines.append("Duplicate publication groups detected:")
            for group in duplicate_groups[:10]:
                lines.append(
                    "- {label} ({source_type}, source_id={source_id}): "
                    "{count} rows; latest={latest_publication_id}".format(**group)
                )
        return "\n".join(lines)

    def _llm_detail_summary(self, detail: dict[str, Any]) -> str:
        summary = detail["summary"]
        lines = [
            "Publication detail:",
            (
                f"- {summary['label']} ({summary['source_type']}, id={summary['id']}, "
                f"source={summary['source_name']})"
            ),
            f"- Description: {summary.get('description') or 'no description'}",
        ]
        if "document_workspace" in detail:
            doc = detail["document_workspace"]
            lines.extend(
                [
                    f"- Document text chars: {doc['materialized_text_chars']}",
                    "- Text excerpt:",
                    doc["materialized_text_excerpt"],
                ]
            )
        return "\n".join(lines)


__all__ = ["QueryPublicationsTool"]
