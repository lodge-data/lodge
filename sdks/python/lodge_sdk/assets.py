"""Asset reads, the Python twin of the TypeScript ``assets`` module: lineage,
citations, upstream evidence, search, table previews, and the two byte-valued
reads (entity avatars, stored file content)."""

from __future__ import annotations

import re
import uuid as _uuid_module
from typing import Any, Literal, Optional, Sequence
from urllib.parse import quote

from lodge_sdk.client import BinaryResponse, LodgeClient

LineageDirection = Literal["upstream", "downstream", "both"]
CitationDirection = Literal["incoming", "outgoing"]

_UUID = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$", re.I
)
#: Asset kinds are a path segment, so they may not introduce one.
_KIND = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")


class AssetRequestError(ValueError):
    """An option failed validation before any request was sent."""


def _uuid(value: Any, name: str) -> str:
    text = str(value)
    if not _UUID.match(text):
        raise AssetRequestError(f"{name} must be a UUID.")
    return text


def _kind(value: Any, name: str) -> str:
    text = str(value)
    if not _KIND.match(text):
        raise AssetRequestError(f"{name} is not a valid asset kind.")
    return text


def _integer(value: Any, name: str, fallback: int, minimum: int, maximum: int) -> int:
    """Bounds are checked here as well as on the server because these are
    paging and fan-out limits: a caller asking for depth 50 should be told so
    before the request, not after the server spends work refusing it."""
    if value is None:
        return fallback
    if not isinstance(value, int) or isinstance(value, bool):
        raise AssetRequestError(f"{name} must be an integer.")
    if value < minimum or value > maximum:
        raise AssetRequestError(f"{name} must be between {minimum} and {maximum}.")
    return value


def sniff_image_content_type(content: bytes) -> str:
    """Avatars are stored as opaque bytes with no recorded media type, so the
    type is read off the leading bytes."""
    if content[:8].startswith(b"\x89PNG"):
        return "image/png"
    if content[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    # RIFF/WEBP offsets are absolute, so they are read before any trimming;
    # only the SVG probe tolerates leading whitespace, because XML may.
    head = content[:64].decode("utf-8", errors="ignore")
    if head.startswith("GIF8"):
        return "image/gif"
    if head.startswith("RIFF") and head[8:12] == "WEBP":
        return "image/webp"
    if "<svg" in head:
        return "image/svg+xml"
    return "application/octet-stream"


class AssetReads:
    """Asset reads scoped to one project."""

    def __init__(self, client: LodgeClient, project_id: str | _uuid_module.UUID) -> None:
        if not project_id:
            raise AssetRequestError("project_id is required.")
        self._client = client
        self._project_id = str(project_id)

    def _params(self, **query: Any) -> dict[str, Any]:
        params: dict[str, Any] = {"project_id": self._project_id}
        params.update({k: v for k, v in query.items() if v is not None and v != []})
        return params

    def _asset_path(self, kind: str, asset_id: str, suffix: str) -> str:
        return (
            f"/api/assets/{_kind(kind, 'kind')}/"
            f"{quote(_uuid(asset_id, 'asset_id'), safe='')}{suffix}"
        )

    def get_asset_lineage(
        self,
        kind: str,
        asset_id: str,
        *,
        direction: Optional[LineageDirection] = None,
        depth: Optional[int] = None,
        max_nodes: Optional[int] = None,
        max_edges: Optional[int] = None,
        max_ms: Optional[int] = None,
    ) -> Any:
        if direction is not None and direction not in ("upstream", "downstream", "both"):
            raise AssetRequestError("direction must be upstream, downstream, or both.")
        return self._client.get(
            self._asset_path(kind, asset_id, "/lineage"),
            params=self._params(
                direction=direction,
                depth=_integer(depth, "depth", 2, 0, 10),
                max_nodes=_integer(max_nodes, "max_nodes", 250, 1, 500),
                max_edges=_integer(max_edges, "max_edges", 750, 0, 1_500),
                max_ms=_integer(max_ms, "max_ms", 1_000, 1, 3_000),
            ),
        )

    def get_asset_citations(
        self,
        kind: str,
        asset_id: str,
        *,
        direction: Optional[CitationDirection] = None,
        emitter_kind: Optional[str] = None,
        limit: Optional[int] = None,
        offset: Optional[int] = None,
    ) -> Any:
        if direction is not None and direction not in ("incoming", "outgoing"):
            raise AssetRequestError("direction must be incoming or outgoing.")
        if emitter_kind is not None and (
            not isinstance(emitter_kind, str) or len(emitter_kind) > 32
        ):
            raise AssetRequestError("emitter_kind must be a string of at most 32 characters.")
        return self._client.get(
            self._asset_path(kind, asset_id, "/citations"),
            params=self._params(
                direction=direction,
                emitter_kind=emitter_kind,
                limit=_integer(limit, "limit", 100, 1, 500),
                offset=_integer(offset, "offset", 0, 0, 1_000_000),
            ),
        )

    def get_asset_upstream_evidence(self, kind: str, asset_id: str) -> Any:
        return self._client.get(
            self._asset_path(kind, asset_id, "/upstream-evidence"),
            params=self._params(),
        )

    def search_assets(
        self,
        query: str = "",
        *,
        kinds: Optional[Sequence[str]] = None,
        size: Optional[int] = None,
        offset: Optional[int] = None,
        include_archived: Optional[bool] = None,
    ) -> Any:
        if not isinstance(query, str) or len(query) > 500:
            raise AssetRequestError("query must be a string of at most 500 characters.")
        checked = [_kind(item, "kinds") for item in (kinds or [])]
        if include_archived is not None and not isinstance(include_archived, bool):
            raise AssetRequestError("include_archived must be a boolean.")
        return self._client.get(
            "/api/search/assets",
            params=self._params(
                q=query or None,
                kind=checked,
                size=_integer(size, "size", 25, 1, 200),
                # The server names this one `from`, which is a keyword here.
                **{"from": _integer(offset, "offset", 0, 0, 1_000_000)},
                include_archived=include_archived,
            ),
        )

    def preview_table(
        self,
        table_id: str,
        *,
        limit: Optional[int] = None,
        as_of_transaction: Optional[str] = None,
    ) -> Any:
        return self._client.get(
            f"/api/tables/{quote(_uuid(table_id, 'table_id'), safe='')}/preview",
            params=self._params(
                limit=_integer(limit, "limit", 20, 1, 100),
                as_of_transaction=(
                    None
                    if as_of_transaction is None
                    else _uuid(as_of_transaction, "as_of_transaction")
                ),
            ),
        )

    def get_entity_avatar(self, entity_id: str) -> Optional[dict[str, Any]]:
        """``None`` when the entity has no avatar, which is the common case."""
        identifier = _uuid(entity_id, "entity_id")
        response: BinaryResponse = self._client.request_binary(
            f"/api/assets/entity/{quote(identifier, safe='')}/avatar"
        )
        if response.status == 404:
            return None
        return {
            "content": response.content,
            "content_type": sniff_image_content_type(response.content),
        }

    def get_file_content(self, file_id: str) -> dict[str, Any]:
        identifier = _uuid(file_id, "file_id")
        response = self._client.request_binary(
            f"/api/projects/{quote(self._project_id, safe='')}"
            f"/files/{quote(identifier, safe='')}/content"
        )
        return {
            "content": response.content,
            "content_type": response.content_type or "application/octet-stream",
        }

    def upload_file(
        self, content: bytes, *, filename: str, content_type: str = "application/octet-stream"
    ) -> dict[str, Any]:
        """Store a file in the project; returns its record, including ``id``.

        Pass the id as ``evidence_file_ids`` to ``operations.create_entity``.
        """
        if not isinstance(content, (bytes, bytearray)) or not content:
            raise AssetRequestError("upload_file requires non-empty bytes.")
        if not isinstance(filename, str) or not filename.strip():
            raise AssetRequestError("upload_file requires a filename.")
        return dict(
            self._client.post(
                f"/api/projects/{quote(self._project_id, safe='')}/files/upload",
                files={"file": (filename.strip(), bytes(content), content_type)},
            )
        )
