"""Unit tests for :mod:`backend.core.wopi.seed`.

Exercises the pure helpers (``pandoc_md_to_docx``,
``_source_docx_bytes``) and the orchestrator (``seed_initial_docx``)
without standing up the full create-workspace HTTP stack. The
end-to-end integration test (workspace POST → blob_key set → WOPI
opens) lives alongside the other api-layer document_workspace tests.

The pandoc subprocess is real in this file — pandoc is in the api
container's PATH (Dockerfile gained it for the migration script in iter
6 and the runtime image keeps it for live conversions). Mocking it
would only test our argv handling, not the real conversion path that
actually ships.
"""

from __future__ import annotations

import io
import subprocess
import uuid
import zipfile
from typing import Optional
from unittest.mock import MagicMock, patch

import pytest

from backend.core.wopi.seed import (
    WorkspaceSeedError,
    _source_docx_bytes,
    load_or_recover_docx_blob,
    pandoc_md_to_docx,
    seed_initial_docx,
)
from backend.models.assets.edges import EMITTER_KIND_SYSTEM, EmitterEnvelope
from backend.models.assets.provenance_operations import ORIGIN_DETERMINISTIC_SYSTEM
from backend.models.documents.documents import Document
from backend.modules.object_storage.base import ObjectNotFoundError


def _assert_is_docx(blob: bytes) -> None:
    """A docx is a ZIP archive — verify the magic bytes round-trip and
    the ``word/document.xml`` part exists. Catches the easy regression
    where pandoc's argv changes and we silently start producing odt or
    raw HTML."""
    assert blob[:2] == b"PK", f"not a zip: starts with {blob[:4]!r}"
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        names = zf.namelist()
    assert "word/document.xml" in names, f"no word/document.xml in {names}"


# ---------------------------------------------------------------------------
# pandoc_md_to_docx
# ---------------------------------------------------------------------------


def test_pandoc_md_to_docx_empty_input_returns_valid_docx() -> None:
    """Pandoc with empty stdin is supposed to produce a valid empty
    docx, not error. This is the path a brand-new blank workspace takes
    — if it broke, every freshly created workspace would 500 at the
    create-endpoint."""
    blob = pandoc_md_to_docx("")
    _assert_is_docx(blob)


def test_pandoc_md_to_docx_round_trips_markdown() -> None:
    """Real conversion produces a docx whose document.xml contains the
    input text. Confirms the GFM filter is the one pandoc sees, not a
    silent default-format fallback."""
    blob = pandoc_md_to_docx("# A heading\n\nSome **bold** body.\n")
    _assert_is_docx(blob)
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        body = zf.read("word/document.xml").decode("utf-8")
    assert "A heading" in body
    assert "Some" in body
    assert "bold" in body


def test_pandoc_md_to_docx_raises_when_pandoc_missing() -> None:
    """The Dockerfile installs pandoc; an empty PATH means the image
    drifted. Surface as ``WorkspaceSeedError`` so callers can 500
    deterministically instead of leaking ``FileNotFoundError``."""
    with patch("subprocess.run", side_effect=FileNotFoundError):
        with pytest.raises(WorkspaceSeedError) as exc:
            pandoc_md_to_docx("body")
    assert "pandoc binary not on PATH" in str(exc.value)


def test_pandoc_md_to_docx_raises_on_nonzero_exit() -> None:
    """A pandoc syntax/parse error returns nonzero — wrap as our error
    type so the api endpoint can surface a 500 with a clear message."""
    mock_result = MagicMock(returncode=1, stderr=b"pandoc: bad input")
    with patch("subprocess.run", return_value=mock_result):
        with pytest.raises(WorkspaceSeedError) as exc:
            pandoc_md_to_docx("body")
    assert "pandoc exit 1" in str(exc.value)


def test_pandoc_md_to_docx_raises_on_timeout() -> None:
    """Pandoc hang past the 120s ceiling raises TimeoutExpired — wrap
    so caller doesn't have to know about subprocess types."""
    with patch(
        "subprocess.run",
        side_effect=subprocess.TimeoutExpired(cmd="pandoc", timeout=120),
    ):
        with pytest.raises(WorkspaceSeedError) as exc:
            pandoc_md_to_docx("body")
    assert "timed out" in str(exc.value).lower()


# ---------------------------------------------------------------------------
# _source_docx_bytes
# ---------------------------------------------------------------------------


def _make_source(
    *,
    mime: str = "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    blob_key: Optional[str] = "documents/abc.docx",
) -> Document:
    return Document(
        id=uuid.uuid4(),
        title="Source",
        source_path="/tmp/x",
        mime_type=mime,
        project_id=uuid.uuid4(),
        processing_status="complete",
        kind="text",
        content_hash="h",
        chunk_count=1,
        original_blob_key=blob_key,
    )


def test_source_docx_bytes_none_when_no_source() -> None:
    assert _source_docx_bytes(MagicMock(), None) is None


def test_source_docx_bytes_none_when_source_lacks_blob_key() -> None:
    """A docx-typed source with no ``original_blob_key`` can't be the
    fast path — we have no bytes to copy. Caller must fall through to
    pandoc on the workspace's seed text."""
    source = _make_source(blob_key=None)
    assert _source_docx_bytes(MagicMock(), source) is None


def test_source_docx_bytes_none_when_mime_is_not_docx() -> None:
    """A text/plain or PDF source — even with bytes available — isn't a
    docx, so we'd be misrepresenting the fidelity if we copied it
    verbatim. Caller pandoc-converts the extracted text instead."""
    source = _make_source(mime="text/plain")
    assert _source_docx_bytes(MagicMock(), source) is None


def test_source_docx_bytes_none_when_mime_is_missing() -> None:
    """Defensive: pre-cutover Documents may have None mime_type. Don't
    raise on attribute access — fall through to pandoc."""
    source = _make_source()
    source.mime_type = None  # type: ignore[assignment]
    assert _source_docx_bytes(MagicMock(), source) is None


def test_source_docx_bytes_returns_bytes_when_storage_succeeds() -> None:
    source = _make_source()
    fake_bytes = b"PK\x03\x04docx-bytes"

    storage_mock = MagicMock()
    storage_mock.get.return_value = fake_bytes
    with patch("backend.core.wopi.seed.get_object_storage", return_value=storage_mock):
        result = _source_docx_bytes(MagicMock(), source)
    assert result == fake_bytes
    storage_mock.get.assert_called_once_with("documents/abc.docx")


def test_source_docx_bytes_returns_none_when_storage_fails() -> None:
    """Object-storage hiccup must NOT block workspace creation. The
    caller falls through to pandoc on the seed text, producing a
    lower-fidelity but valid docx."""
    source = _make_source()
    storage_mock = MagicMock()
    storage_mock.get.side_effect = RuntimeError("S3 timeout")
    with patch("backend.core.wopi.seed.get_object_storage", return_value=storage_mock):
        result = _source_docx_bytes(MagicMock(), source)
    assert result is None


# ---------------------------------------------------------------------------
# seed_initial_docx (orchestrator)
# ---------------------------------------------------------------------------


def test_seed_initial_docx_uses_pandoc_when_no_source() -> None:
    """No source → pandoc path. Verify ``persist_new_docx_revision``
    is called with pandoc-shaped bytes and the returned path string is
    ``"pandoc"`` so audit logs can attribute the route."""
    workspace = MagicMock()
    workspace.id = uuid.uuid4()
    actor = uuid.uuid4()

    with patch("backend.core.wopi.seed.persist_new_docx_revision") as persist:
        path = seed_initial_docx(
            MagicMock(),
            workspace,
            source_doc=None,
            seed_markdown="# Hello",
            actor_id=actor,
            label="initial",
        )

    assert path == "pandoc"
    persist.assert_called_once()
    kwargs = persist.call_args.kwargs
    _assert_is_docx(kwargs["new_bytes"])
    assert kwargs["label"] == "initial"
    assert kwargs["actor_id"] == actor
    assert kwargs["origin_class"] == ORIGIN_DETERMINISTIC_SYSTEM
    assert kwargs["emitter"].emitter_kind == EMITTER_KIND_SYSTEM
    assert kwargs["emitter"].user_id == kwargs["actor_id"]
    assert kwargs["tool_name"] == "document_workspace.seed_docx"


def test_seed_initial_docx_uses_source_bytes_when_source_is_docx() -> None:
    """Docx-typed source with stored bytes → source_bytes path. Verify
    pandoc is NOT invoked (we'd lose fidelity) and ``persist`` receives
    the source's original bytes verbatim."""
    source = _make_source()
    fake_bytes = b"PK\x03\x04source-docx-bytes"

    storage_mock = MagicMock()
    storage_mock.get.return_value = fake_bytes
    workspace = MagicMock()
    workspace.id = uuid.uuid4()

    with (
        patch("backend.core.wopi.seed.get_object_storage", return_value=storage_mock),
        patch("backend.core.wopi.seed.persist_new_docx_revision") as persist,
        patch("backend.core.wopi.seed.pandoc_md_to_docx") as pandoc_spy,
    ):
        path = seed_initial_docx(
            MagicMock(),
            workspace,
            source_doc=source,
            seed_markdown="ignored when source path wins",
            actor_id=None,
            label="original source",
        )

    assert path == "source_bytes"
    pandoc_spy.assert_not_called()
    persist.assert_called_once()
    kwargs = persist.call_args.kwargs
    assert kwargs["new_bytes"] == fake_bytes
    assert kwargs["origin_class"] == ORIGIN_DETERMINISTIC_SYSTEM
    assert kwargs["emitter"].emitter_kind == EMITTER_KIND_SYSTEM
    assert kwargs["emitter"].user_id == kwargs["actor_id"]
    assert kwargs["tool_name"] == "document_workspace.seed_docx"


def test_seed_initial_docx_falls_through_to_pandoc_on_storage_failure() -> None:
    """Storage error on the source fast path → pandoc fallback. This is
    the resilience path: a workspace must still be creatable when S3
    hiccups, just with lower-fidelity bytes."""
    source = _make_source()

    storage_mock = MagicMock()
    storage_mock.get.side_effect = RuntimeError("transient s3 error")
    workspace = MagicMock()
    workspace.id = uuid.uuid4()

    with (
        patch("backend.core.wopi.seed.get_object_storage", return_value=storage_mock),
        patch("backend.core.wopi.seed.persist_new_docx_revision") as persist,
    ):
        path = seed_initial_docx(
            MagicMock(),
            workspace,
            source_doc=source,
            seed_markdown="# Fallback body",
            actor_id=None,
            label="original source",
        )

    assert path == "pandoc"
    kwargs = persist.call_args.kwargs
    _assert_is_docx(kwargs["new_bytes"])
    assert kwargs["origin_class"] == ORIGIN_DETERMINISTIC_SYSTEM
    assert kwargs["emitter"].emitter_kind == EMITTER_KIND_SYSTEM
    assert kwargs["emitter"].user_id == kwargs["actor_id"]
    assert kwargs["tool_name"] == "document_workspace.seed_docx"


def test_load_or_recover_docx_blob_repairs_missing_current_blob() -> None:
    workspace = MagicMock()
    workspace.id = uuid.uuid4()
    workspace.blob_key = "document-workspaces/example/missing.docx"
    workspace.materialized_text = "Recovered body"
    actor = uuid.uuid4()
    recovered_bytes = b"PK\x03\x04recovered"

    storage_mock = MagicMock()
    session = MagicMock()
    storage_mock.get.side_effect = ObjectNotFoundError("missing")
    with (
        patch("backend.core.wopi.seed.get_object_storage", return_value=storage_mock),
        patch("backend.core.wopi.seed.pandoc_md_to_docx", return_value=recovered_bytes),
        patch("backend.core.wopi.seed.persist_new_docx_revision") as persist,
    ):
        data, recovered = load_or_recover_docx_blob(
            session,
            workspace,
            actor_id=actor,
            label="repair",
        )

    assert data == recovered_bytes
    assert recovered is True
    persist.assert_called_once_with(
        session,
        workspace,
        new_bytes=recovered_bytes,
        label="repair",
        actor_id=actor,
        origin_class=ORIGIN_DETERMINISTIC_SYSTEM,
        emitter=EmitterEnvelope(emitter_kind=EMITTER_KIND_SYSTEM, user_id=actor),
        tool_name="document_workspace.recover_docx",
    )
