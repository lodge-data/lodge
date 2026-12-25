"""LibreOffice UNO bridge — the soffice-talking layer behind every endpoint.

A module-level threading.Lock serializes all bridge calls because
soffice's service manager is not thread-safe for concurrent document
opens. Callers reach this module via FastAPI's ``run_in_threadpool`` so
the event loop stays free; the lock just protects soffice itself. For
higher throughput, scale by running multiple sidecar replicas behind a
load balancer rather than relaxing this lock.
"""

from __future__ import annotations

import logging
import os
import tempfile
import threading
import time
from contextlib import contextmanager
from typing import Any, Iterator

import uno  # provided by the system python3-uno package
from com.sun.star.beans import PropertyValue
from com.sun.star.connection import NoConnectException

logger = logging.getLogger("lodge_uno.bridge")

_SOFFICE_URI = "uno:socket,host=127.0.0.1,port=2002;urp;StarOffice.ComponentContext"

# soffice is single-threaded for service-manager operations. Serialize
# all bridge calls. The lock is held across load → operate → save →
# close so document handles never overlap.
_lock = threading.Lock()

# Filter names recognized by LibreOffice for export. "MS Word 2007 XML"
# is the modern docx filter (not "MS Word 97" which is .doc).
FILTERS = {
    "docx": "MS Word 2007 XML",
    "xlsx": "Calc MS Excel 2007 XML",
    "pdf": "writer_pdf_Export",
    "html": "HTML (StarWriter)",
    "txt": "Text",
    "odt": "writer8",
}

CONTENT_TYPES = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pdf": "application/pdf",
    "html": "text/html; charset=utf-8",
    "txt": "text/plain; charset=utf-8",
    "odt": "application/vnd.oasis.opendocument.text",
}


def _prop(name: str, value: Any) -> PropertyValue:
    p = PropertyValue()
    p.Name = name
    p.Value = value
    return p


def _resolve_context() -> Any:
    """Connect to the running soffice. Short retry loop so brief
    soffice hiccups (e.g. mid-restart) don't surface as 5xx."""
    local_ctx = uno.getComponentContext()
    resolver = local_ctx.ServiceManager.createInstanceWithContext(
        "com.sun.star.bridge.UnoUrlResolver", local_ctx
    )
    last_err: Exception | None = None
    for delay in (0.0, 0.2, 0.5, 1.0, 2.0):
        if delay:
            time.sleep(delay)
        try:
            return resolver.resolve(_SOFFICE_URI)
        except NoConnectException as exc:
            last_err = exc
    raise RuntimeError(f"could not connect to soffice on :2002: {last_err}")


def soffice_reachable() -> bool:
    """Used by /health. Single-attempt probe (no retry chain) so the
    healthcheck stays well inside docker's 5s timeout even when soffice
    is down — the retry logic in _resolve_context() is for request-path
    transient hiccups, not liveness detection. Also independent of the
    bridge lock so health probes don't contend with in-flight work."""
    local_ctx = uno.getComponentContext()
    resolver = local_ctx.ServiceManager.createInstanceWithContext(
        "com.sun.star.bridge.UnoUrlResolver", local_ctx
    )
    try:
        resolver.resolve(_SOFFICE_URI)
        return True
    except NoConnectException:
        return False
    except Exception:
        logger.warning("soffice probe raised unexpected error", exc_info=True)
        return False


@contextmanager
def _open_doc(input_bytes: bytes, ext: str = "docx") -> Iterator[Any]:
    """Holds the bridge lock for the entire load → operate → save →
    close cycle. The UNO connect happens BEFORE acquiring the lock so a
    slow resolver retry under soffice hiccup doesn't queue other
    callers behind a sleeping lock holder."""
    in_fd, in_path = tempfile.mkstemp(suffix=f".{ext}", prefix="lodge_uno_in_")
    os.close(in_fd)
    try:
        with open(in_path, "wb") as f:
            f.write(input_bytes)
        ctx = _resolve_context()
        with _lock:
            desktop = ctx.ServiceManager.createInstanceWithContext(
                "com.sun.star.frame.Desktop", ctx
            )
            load_props = (_prop("Hidden", True), _prop("ReadOnly", False))
            url = uno.systemPathToFileUrl(in_path)
            doc = desktop.loadComponentFromURL(url, "_blank", 0, load_props)
            if doc is None:
                raise RuntimeError(f"soffice returned None loading {url}")
            try:
                yield doc
            finally:
                try:
                    doc.close(True)
                except Exception:
                    logger.warning("doc.close raised", exc_info=True)
    finally:
        try:
            os.unlink(in_path)
        except FileNotFoundError:
            pass


#: PDF export filters are document-type specific. ``writer_pdf_Export`` only
#: works for Writer docs; an Impress/Calc/Draw document needs its own filter or
#: soffice fails the store. Pick by the loaded document's services.
_PDF_EXPORT_FILTERS = (
    ("com.sun.star.presentation.PresentationDocument", "impress_pdf_Export"),
    ("com.sun.star.sheet.SpreadsheetDocument", "calc_pdf_Export"),
    ("com.sun.star.drawing.DrawingDocument", "draw_pdf_Export"),
)


def _filter_for(doc: Any, fmt: str) -> str:
    """Export filter for ``fmt``. PDF resolves by document type so decks
    (Impress) and sheets (Calc) export correctly, not just Writer docs."""
    if fmt == "pdf":
        for service, filter_name in _PDF_EXPORT_FILTERS:
            try:
                if doc.supportsService(service):
                    return filter_name
            except Exception:  # noqa: BLE001 - fall through to the Writer default
                pass
        return FILTERS["pdf"]
    return FILTERS[fmt]


def _save(doc: Any, fmt: str) -> bytes:
    if fmt not in FILTERS:
        raise ValueError(f"unsupported output format: {fmt}")
    out_fd, out_path = tempfile.mkstemp(suffix=f".{fmt}", prefix="lodge_uno_out_")
    os.close(out_fd)
    try:
        store_props = (_prop("FilterName", _filter_for(doc, fmt)), _prop("Overwrite", True))
        doc.storeToURL(uno.systemPathToFileUrl(out_path), store_props)
        with open(out_path, "rb") as f:
            return f.read()
    finally:
        try:
            os.unlink(out_path)
        except FileNotFoundError:
            pass


def convert(input_bytes: bytes, to_format: str, from_format: str = "docx") -> bytes:
    """Convert Office bytes → {docx, pdf, html, txt, odt}.

    ``from_format`` is the input's extension (docx/pptx/xlsx/...). soffice's
    type detection keys off the temp file's extension, so a wrong one (e.g. a
    pptx written as ``.docx``) makes the load fail — name it correctly.
    """
    ext = (from_format or "docx").strip().lower().lstrip(".") or "docx"
    with _open_doc(input_bytes, ext=ext) as doc:
        return _save(doc, to_format)


def extract_text(input_bytes: bytes) -> dict[str, Any]:
    """Returns the document as plaintext plus a paragraph-level
    breakdown. Used by the search-indexing pipeline (whole-document
    text → sha256 → chunk → embed) and by the agent's read_text when
    the cached materialized_text is stale."""
    with _open_doc(input_bytes) as doc:
        paragraphs: list[dict[str, Any]] = []
        text_obj = doc.getText()
        enum = text_obj.createEnumeration()
        idx = 0
        while enum.hasMoreElements():
            elem = enum.nextElement()
            if not elem.supportsService("com.sun.star.text.Paragraph"):
                continue
            style = getattr(elem, "ParaStyleName", "") or ""
            text = elem.getString()
            paragraphs.append({"index": idx, "text": text, "style": style})
            idx += 1
        full = "\n".join(p["text"] for p in paragraphs)
        return {"text": full, "paragraphs": paragraphs}


def find_replace(input_bytes: bytes, replacements: list[dict[str, Any]]) -> tuple[bytes, int]:
    """Applies each replacement in order. Returns (output_docx, total_count).
    Each replacement is {find, replace, regex?, match_case?, whole_word?}."""
    with _open_doc(input_bytes) as doc:
        total = 0
        for rep in replacements:
            descriptor = doc.createReplaceDescriptor()
            descriptor.SearchString = rep["find"]
            descriptor.ReplaceString = rep.get("replace", "")
            # UNO SearchDescriptor uses these attribute names; defaults
            # are False on a freshly-created descriptor but we set them
            # explicitly so callers' intent is preserved across UNO
            # versions that might change defaults.
            descriptor.SearchCaseSensitive = bool(rep.get("match_case", False))
            descriptor.SearchRegularExpression = bool(rep.get("regex", False))
            descriptor.SearchWords = bool(rep.get("whole_word", False))
            count = doc.replaceAll(descriptor)
            total += int(count)
        out = _save(doc, "docx")
        return out, total


def append_paragraph(input_bytes: bytes, text: str, style: str | None = None) -> bytes:
    """Inserts a new paragraph at end-of-body. If ``style`` is given
    (e.g. ``"Heading 1"``), applies it to the new paragraph."""
    # ControlCharacter.PARAGRAPH_BREAK == 0 in the LibreOffice enum;
    # importing the namespace is the canonical way but a direct int is
    # also valid. Use the import for readability.
    from com.sun.star.text.ControlCharacter import PARAGRAPH_BREAK

    with _open_doc(input_bytes) as doc:
        body = doc.getText()
        cursor = body.createTextCursorByRange(body.getEnd())
        # If the body already has content, the existing final paragraph
        # ends right where the cursor sits; insert a break to make a
        # fresh paragraph for our text. If the body is empty (only one
        # default paragraph with no text), the break would create an
        # unwanted blank line — detect that case by checking string.
        if body.getString():
            body.insertControlCharacter(cursor, PARAGRAPH_BREAK, False)
        if style:
            cursor.ParaStyleName = style
        body.insertString(cursor, text, False)
        return _save(doc, "docx")


def insert_comment(
    input_bytes: bytes,
    anchor_find: str,
    body: str,
    author: str,
    initials: str = "",
) -> bytes:
    """Inserts an OOXML annotation (Word comment) anchored to the
    first occurrence of ``anchor_find`` in the document. Raises
    ValueError if the anchor text isn't found."""
    with _open_doc(input_bytes) as doc:
        search = doc.createSearchDescriptor()
        search.SearchString = anchor_find
        found = doc.findFirst(search)
        if found is None:
            raise ValueError(f"anchor text not found: {anchor_find!r}")
        annotation = doc.createInstance("com.sun.star.text.TextField.Annotation")
        annotation.Author = author
        annotation.Initials = initials or (author[:2].upper() if author else "AG")
        annotation.Content = body
        # Insert at the end of the found range so the comment anchors
        # to the matched span (Word UI shows the highlighted region).
        end_cursor = doc.getText().createTextCursorByRange(found.getEnd())
        doc.getText().insertTextContent(end_cursor, annotation, False)
        return _save(doc, "docx")


def list_comments(input_bytes: bytes) -> list[dict[str, Any]]:
    """Returns every OOXML annotation in the document, in document
    order, as ``{id, author, initials, body, anchor_text, created_at}``."""
    with _open_doc(input_bytes) as doc:
        out: list[dict[str, Any]] = []
        fields = doc.getTextFields()
        enum = fields.createEnumeration()
        idx = 0
        while enum.hasMoreElements():
            field = enum.nextElement()
            if not field.supportsService("com.sun.star.text.TextField.Annotation"):
                continue
            anchor_text = ""
            try:
                anchor = field.getAnchor()
                if anchor is not None:
                    anchor_text = anchor.getString()[:200]
            except Exception:
                pass
            created_at = None
            try:
                date_obj = field.Date
                created_at = f"{date_obj.Year:04d}-{date_obj.Month:02d}-{date_obj.Day:02d}"
            except Exception:
                pass
            out.append(
                {
                    "id": idx,
                    "author": getattr(field, "Author", "") or "",
                    "initials": getattr(field, "Initials", "") or "",
                    "body": getattr(field, "Content", "") or "",
                    "anchor_text": anchor_text,
                    "created_at": created_at,
                }
            )
            idx += 1
        return out
