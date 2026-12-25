"""Markdown, HTML, PDF, and docx export helpers for document workspaces.

After the LibreOffice cutover, workspaces have a docx blob
in object storage. The blob is the source of truth; the cached
``materialized_text`` is the indexer's plaintext cache (refreshed by
the reextract worker).

Export route per format:

* ``markdown``  — return the cached materialized_text (already
                   plaintext-ish; the reextract worker keeps it fresh
                   against the docx). For legacy BlockNote workspaces
                   without a blob, fall back to the BlockNote-block
                   markdown serializer.
* ``html`` / ``pdf`` / ``odt`` / ``docx`` — route through the UNO
                   sidecar's ``/convert`` endpoint when the workspace
                   has a docx blob. For legacy workspaces, fall back
                   to the in-process BlockNote renderer (HTML/PDF
                   only; ``odt`` and ``docx`` were unsupported on the
                   legacy path).
"""

from __future__ import annotations

import html
import logging
from typing import Any

import backend.core.wopi.uno_client as uno_client
from backend.models.documents.workspaces import DocumentWorkspace
from backend.modules.object_storage.factory import get_object_storage
from backend.modules.reports.export import markdown_to_pdf

logger = logging.getLogger(__name__)

_FILENAME_SUFFIXES = {
    "markdown": "md",
    "html": "html",
    "pdf": "pdf",
    "docx": "docx",
    "odt": "odt",
}

_CONTENT_TYPES = {
    "markdown": "text/markdown; charset=utf-8",
    "html": "text/html; charset=utf-8",
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "odt": "application/vnd.oasis.opendocument.text",
}


class ExportError(RuntimeError):
    """Raised when the export pipeline fails for a reason the route
    should surface as a 5xx with a redacted message — typically a
    UNO sidecar error or an unreadable blob. The original error is
    chained via ``__cause__`` for log inspection."""


def export_filename(name: str, export_format: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in ("-", "_") else "-" for ch in name.strip())
    cleaned = "-".join(part for part in cleaned.split("-") if part) or "document-workspace"
    suffix = _FILENAME_SUFFIXES.get(export_format, export_format)
    return f"{cleaned[:80]}.{suffix}"


def content_type_for(export_format: str) -> str:
    """Media type for the export response. Falls back to a generic
    binary type for an unknown format string so the caller still gets
    a sensible Content-Type even if validation drifted."""
    return _CONTENT_TYPES.get(export_format, "application/octet-stream")


def export_workspace(workspace: DocumentWorkspace, export_format: str) -> bytes:
    """Render the workspace in ``export_format`` and return the bytes.

    Picks between the UNO sidecar (docx-backed workspaces) and the
    legacy BlockNote in-process renderer (kill-switch / pre-migration
    workspaces). Raises :class:`ExportError` on sidecar failure or
    unreadable blob; raises ``ValueError`` for an unsupported format.
    """
    if export_format not in _CONTENT_TYPES:
        raise ValueError(f"unsupported export format: {export_format!r}")
    if workspace.blob_key:
        return _export_from_docx_blob(workspace, export_format)
    return _export_from_blocknote(workspace, export_format)


def _export_from_docx_blob(workspace: DocumentWorkspace, export_format: str) -> bytes:
    """Docx-backed workspaces: route through the UNO sidecar (except
    markdown, which lives in the cache, and docx, which is the blob
    itself)."""
    if export_format == "markdown":
        # The reextract worker keeps materialized_text fresh against
        # the docx, so the cache is the right read.
        return (workspace.materialized_text or "").encode("utf-8")

    try:
        blob_bytes = get_object_storage().get(workspace.blob_key)  # type: ignore[arg-type]
    except Exception as exc:
        logger.exception(
            "export failed: object storage read for workspace=%s key=%s",
            workspace.id,
            workspace.blob_key,
        )
        raise ExportError("failed to read docx blob") from exc

    if export_format == "docx":
        return blob_bytes

    # html / pdf / odt — round-trip through UNO.
    try:
        return uno_client.convert(blob_bytes, to_format=export_format)
    except (uno_client.UnoSidecarUnavailable, uno_client.UnoSidecarError) as exc:
        logger.warning(
            "UNO export failed for workspace=%s format=%s: %s",
            workspace.id,
            export_format,
            exc,
        )
        raise ExportError("export pipeline unavailable") from exc


def _export_from_blocknote(workspace: DocumentWorkspace, export_format: str) -> bytes:
    """Legacy BlockNote path. Kept for environments running under
    the kill-switch (``VITE_DOCUMENT_WORKSPACE_BACKEND=blocknote``)
    or with workspaces that haven't been migrated yet. Will be
    deleted in the BlockNote-cleanup PR after the cutover bakes
    one release cycle."""
    if export_format == "markdown":
        return workspace_markdown(workspace).encode("utf-8")
    if export_format == "html":
        return workspace_html(workspace).encode("utf-8")
    if export_format == "pdf":
        return workspace_pdf(workspace)
    # docx / odt were never wired through the BlockNote renderer.
    raise ValueError(
        f"export format {export_format!r} requires a docx-backed workspace; "
        "this workspace is still on the legacy BlockNote editor"
    )


def workspace_markdown(workspace: DocumentWorkspace) -> str:
    if (workspace.materialized_text or "").strip():
        return workspace.materialized_text
    return "\n\n".join(_block_to_markdown(block) for block in _workspace_blocks(workspace)).strip()


def workspace_pdf(workspace: DocumentWorkspace) -> bytes:
    """Render the workspace as a PDF, using the same renderer as the
    report exporter. Body is the workspace's markdown (BlockNote-derived
    if available, raw materialized_text otherwise).

    Title falls back to a non-empty placeholder so reportlab's
    SimpleDocTemplate doesn't reject an empty Paragraph.
    """
    title = (workspace.name or "").strip() or "Untitled document"
    body = workspace_markdown(workspace)
    return markdown_to_pdf(title, body)


def workspace_html(workspace: DocumentWorkspace) -> str:
    blocks = _workspace_blocks(workspace)
    body = "\n".join(_block_to_html(block) for block in blocks)
    if not body:
        paragraphs = [
            f"<p>{html.escape(part)}</p>"
            for part in (workspace.materialized_text or "").split("\n\n")
            if part
        ]
        body = "\n".join(paragraphs) or "<p></p>"
    title = html.escape(workspace.name)
    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '  <meta charset="utf-8">\n'
        f"  <title>{title}</title>\n"
        "</head>\n"
        "<body>\n"
        f"{body}\n"
        "</body>\n"
        "</html>\n"
    )


def _workspace_blocks(workspace: DocumentWorkspace) -> list[dict[str, Any]]:
    # Pre-cutover BlockNote-shaped JSON is preserved under
    # ``legacy_blocknote_json`` (renamed in migration 0187). The
    # blocknote-formatted export path still consumes it for any
    # workspace that hasn't been re-saved through the WOPI host yet.
    materialized = (
        workspace.legacy_blocknote_json if isinstance(workspace.legacy_blocknote_json, dict) else {}
    )
    blocks = materialized.get("blocks")
    if materialized.get("format") == "blocknote" and isinstance(blocks, list):
        return [block for block in blocks if isinstance(block, dict)]
    return []


def _block_props(block: dict[str, Any]) -> dict[str, Any]:
    props = block.get("props")
    return props if isinstance(props, dict) else {}


def _inline_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    out: list[str] = []
    for entry in content:
        if isinstance(entry, str):
            out.append(entry)
        elif isinstance(entry, dict):
            text = entry.get("text")
            if isinstance(text, str):
                out.append(text)
            nested = entry.get("content")
            if nested is not content:
                out.append(_inline_text(nested))
    return "".join(out)


def _inline_html(content: Any) -> str:
    if isinstance(content, str):
        return html.escape(content)
    if not isinstance(content, list):
        return ""
    out: list[str] = []
    for entry in content:
        if isinstance(entry, str):
            out.append(html.escape(entry))
            continue
        if not isinstance(entry, dict):
            continue
        rendered = html.escape(str(entry.get("text") or ""))
        raw_styles = entry.get("styles")
        styles = raw_styles if isinstance(raw_styles, dict) else {}
        if styles.get("bold"):
            rendered = f"<strong>{rendered}</strong>"
        if styles.get("italic"):
            rendered = f"<em>{rendered}</em>"
        if styles.get("underline"):
            rendered = f"<u>{rendered}</u>"
        if styles.get("strike"):
            rendered = f"<s>{rendered}</s>"
        href = entry.get("href") or entry.get("url")
        if isinstance(href, str) and href.startswith(("http://", "https://", "/api/")):
            rendered = f'<a href="{html.escape(href, quote=True)}">{rendered}</a>'
        out.append(rendered)
    return "".join(out)


def _block_to_markdown(block: dict[str, Any]) -> str:
    block_type = str(block.get("type") or "paragraph")
    props = _block_props(block)
    text = _inline_text(block.get("content")).strip()
    children = [child for child in block.get("children") or [] if isinstance(child, dict)]
    child_markdown = "\n".join(_block_to_markdown(child) for child in children).strip()
    suffix = f"\n{child_markdown}" if child_markdown else ""
    if block_type == "heading":
        level = min(max(int(props.get("level") or 2), 1), 6)
        return f"{'#' * level} {text}{suffix}".strip()
    if block_type == "bulletListItem":
        return f"- {text}{suffix}".strip()
    if block_type == "numberedListItem":
        return f"1. {text}{suffix}".strip()
    if block_type == "checkListItem":
        checked = "x" if props.get("checked") else " "
        return f"- [{checked}] {text}{suffix}".strip()
    if block_type == "quote":
        return "\n".join(f"> {line}" for line in text.splitlines()).strip()
    if block_type == "image":
        url = props.get("url") or props.get("src")
        caption = props.get("caption") or text or "image"
        return f"![{caption}]({url})" if isinstance(url, str) else text
    if block_type == "file":
        url = props.get("url")
        name = props.get("name") or props.get("fileName") or text or "file"
        return f"[{name}]({url})" if isinstance(url, str) else text
    return f"{text}{suffix}".strip()


def _block_to_html(block: dict[str, Any]) -> str:
    block_type = str(block.get("type") or "paragraph")
    props = _block_props(block)
    content = _inline_html(block.get("content"))
    children = [child for child in block.get("children") or [] if isinstance(child, dict)]
    child_html = "\n".join(_block_to_html(child) for child in children)
    if block_type == "heading":
        level = min(max(int(props.get("level") or 2), 1), 6)
        return f"<h{level}>{content}</h{level}>{child_html}"
    if block_type == "bulletListItem":
        return f"<ul><li>{content}{child_html}</li></ul>"
    if block_type == "numberedListItem":
        return f"<ol><li>{content}{child_html}</li></ol>"
    if block_type == "checkListItem":
        checked = " checked" if props.get("checked") else ""
        return f'<p><input type="checkbox"{checked} disabled> {content}</p>{child_html}'
    if block_type == "quote":
        return f"<blockquote>{content}</blockquote>{child_html}"
    if block_type == "image":
        url = props.get("url") or props.get("src")
        caption = html.escape(str(props.get("caption") or ""))
        if isinstance(url, str) and url.startswith("/api/"):
            safe_url = html.escape(url, quote=True)
            return (
                f'<figure><img src="{safe_url}" alt="{caption}">'
                f"<figcaption>{caption}</figcaption></figure>"
            )
    if block_type == "file":
        url = props.get("url")
        name = html.escape(str(props.get("name") or props.get("fileName") or "file"))
        if isinstance(url, str) and url.startswith("/api/"):
            return f'<p><a href="{html.escape(url, quote=True)}">{name}</a></p>'
    return f"<p>{content}</p>{child_html}"
