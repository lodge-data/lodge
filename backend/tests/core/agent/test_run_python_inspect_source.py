"""inspect_file: the agent can SEE a staged source, not just parse it.

Pins the gap that produced false work. Asked to recreate an attached PDF
"looking the same", the agent had no way to render an input — verify_document
refused every suffix but .docx/.pptx, and inputs/ was opaque bytes reachable
only through pypdf text extraction. It compared a document it could read to
a document it could not see, and reported a visual match it never made.

These tests hold the read path open: PDFs, images, and Office attachments all
come back as ``_vision_images`` the agent loop turns into image blocks, long
sources page through rather than silently showing only their first pages, and
formats with no layout to look at are refused with a pointer to the right tool.
"""

from __future__ import annotations

from io import BytesIO

import pytest

import backend.core.agent.run_python.inspect_source as inspect_module
from backend.core.agent.run_python.inspect_source import inspect_file
from backend.core.wopi.pdf_preview import PdfRasterizeError, PdfRasterizeUnavailable

pytestmark = pytest.mark.unit


def _session(tmp_path, name: str, data: bytes) -> tuple:
    workdir = tmp_path / "session" / "work"
    inputs = workdir / "inputs"
    inputs.mkdir(parents=True)
    (inputs / name).write_bytes(data)
    return workdir, f"inputs/{name}"


_FILL_BY_MODE = {"RGB": (255, 0, 0), "RGBA": (255, 0, 0, 128), "L": 255}


def _png_bytes(size=(20, 10), mode: str = "RGB") -> bytes:
    from PIL import Image

    buffer = BytesIO()
    Image.new(mode, size, _FILL_BY_MODE[mode]).save(buffer, format="PNG")
    return buffer.getvalue()


def _patch_pdf(monkeypatch, *, pages: int, captured: dict | None = None) -> None:
    """Stand in for poppler: record the page window the caller asked for."""

    def _count(pdf_bytes: bytes) -> int:
        return pages

    def _rasterize(pdf_bytes: bytes, *, dpi: int, max_pages: int, first_page: int = 1):
        if captured is not None:
            captured.update({"dpi": dpi, "max_pages": max_pages, "first_page": first_page})
        last = min(pages, first_page + max_pages - 1)
        return [f"data:image/png;base64,page{n}" for n in range(first_page, last + 1)]

    monkeypatch.setattr("backend.core.wopi.pdf_preview.pdf_page_count", _count)
    monkeypatch.setattr("backend.core.wopi.pdf_preview.rasterize_pdf_pages", _rasterize)


def test_pdf_input_comes_back_as_vision_images(tmp_path, monkeypatch) -> None:
    _patch_pdf(monkeypatch, pages=3)
    workdir, relative = _session(tmp_path, "source.pdf", b"%PDF-1.4 fake")

    result = inspect_file(workdir, relative)

    assert result["ok"] is True
    assert result["kind"] == "pdf"
    assert result["total_pages"] == 3
    assert result["pages_shown"] == [1, 3]
    # The whole point: the loop only surfaces images under this key.
    assert len(result["_vision_images"]) == 3
    assert all(url.startswith("data:image/") for url in result["_vision_images"])
    assert "more_pages" not in result


def test_long_pdf_reports_remaining_pages_instead_of_silently_truncating(
    tmp_path, monkeypatch
) -> None:
    _patch_pdf(monkeypatch, pages=9)
    workdir, relative = _session(tmp_path, "source.pdf", b"%PDF-1.4 fake")

    result = inspect_file(workdir, relative)

    assert result["total_pages"] == 9
    assert result["pages_shown"] == [1, 4]
    # A source seen only in part must say so, or the agent reads four pages
    # of a nine-page design and calls the recreation complete.
    assert "from_page=5" in result["more_pages"]
    assert "Showing pages 1-4 of 9." in result["_vision_caption"]


def test_from_page_pages_through_the_source(tmp_path, monkeypatch) -> None:
    captured: dict = {}
    _patch_pdf(monkeypatch, pages=9, captured=captured)
    workdir, relative = _session(tmp_path, "source.pdf", b"%PDF-1.4 fake")

    result = inspect_file(workdir, relative, from_page=5)

    assert captured["first_page"] == 5
    assert result["pages_shown"] == [5, 8]
    assert "from_page=9" in result["more_pages"]


def test_final_window_reports_no_remaining_pages(tmp_path, monkeypatch) -> None:
    _patch_pdf(monkeypatch, pages=9)
    workdir, relative = _session(tmp_path, "source.pdf", b"%PDF-1.4 fake")

    result = inspect_file(workdir, relative, from_page=9)

    assert result["pages_shown"] == [9, 9]
    assert "more_pages" not in result


def test_from_page_past_the_end_is_an_explicit_error(tmp_path, monkeypatch) -> None:
    _patch_pdf(monkeypatch, pages=3)
    workdir, relative = _session(tmp_path, "source.pdf", b"%PDF-1.4 fake")

    result = inspect_file(workdir, relative, from_page=7)

    assert "3 page(s)" in result["error"]
    assert "_vision_images" not in result


def test_office_input_renders_through_the_uno_sidecar(tmp_path, monkeypatch) -> None:
    _patch_pdf(monkeypatch, pages=2)
    calls: dict = {}

    def _convert(data: bytes, *, to_format: str, from_format: str) -> bytes:
        calls.update({"to_format": to_format, "from_format": from_format})
        return b"%PDF-1.4 converted"

    monkeypatch.setattr("backend.core.wopi.uno_client.convert", _convert)
    workdir, relative = _session(tmp_path, "template.docx", b"PK\x03\x04 fake")

    result = inspect_file(workdir, relative)

    assert calls == {"to_format": "pdf", "from_format": "docx"}
    assert result["kind"] == "office"
    assert len(result["_vision_images"]) == 2


def test_image_input_passes_through_without_rendering(tmp_path) -> None:
    workdir, relative = _session(tmp_path, "logo.png", _png_bytes())

    result = inspect_file(workdir, relative)

    assert result["kind"] == "image"
    assert result["total_pages"] == 1
    assert result["pixel_size"] == [20, 10]
    assert result["_vision_images"][0].startswith("data:image/png;base64,")


def test_transparent_image_is_flattened_onto_white(tmp_path) -> None:
    """An alpha PNG passed through raw reads as a black rectangle to the
    model, which looks like a broken source rather than a transparent one."""
    import base64

    from PIL import Image

    workdir, relative = _session(tmp_path, "mark.png", _png_bytes(mode="RGBA"))

    result = inspect_file(workdir, relative)

    payload = result["_vision_images"][0].split(",", 1)[1]
    rendered = Image.open(BytesIO(base64.b64decode(payload)))
    assert rendered.mode == "RGB"


def test_oversized_image_is_downscaled_to_the_vision_budget(tmp_path) -> None:
    import base64

    from PIL import Image

    workdir, relative = _session(tmp_path, "huge.png", _png_bytes(size=(4000, 2000)))

    result = inspect_file(workdir, relative)

    payload = result["_vision_images"][0].split(",", 1)[1]
    rendered = Image.open(BytesIO(base64.b64decode(payload)))
    assert max(rendered.size) <= inspect_module._IMAGE_MAX_EDGE
    # The reported size stays the file's real dimensions, not the downscale.
    assert result["pixel_size"] == [4000, 2000]


def test_text_format_is_refused_with_a_pointer_to_the_right_tool(tmp_path) -> None:
    workdir, relative = _session(tmp_path, "rows.csv", b"a,b\n1,2\n")

    result = inspect_file(workdir, relative)

    assert "action=run" in result["error"]
    assert "_vision_images" not in result


def test_missing_file_reports_the_path(tmp_path) -> None:
    workdir = tmp_path / "session" / "work"
    (workdir / "inputs").mkdir(parents=True)

    result = inspect_file(workdir, "inputs/nope.pdf")

    assert "no such session file" in result["error"]


def test_path_escape_is_refused(tmp_path) -> None:
    workdir = tmp_path / "session" / "work"
    (workdir / "inputs").mkdir(parents=True)
    (tmp_path / "secret.pdf").write_bytes(b"%PDF-1.4")

    result = inspect_file(workdir, "../../secret.pdf")

    assert "outside the session working directory" in result["error"]


def test_empty_file_is_refused(tmp_path) -> None:
    workdir, relative = _session(tmp_path, "source.pdf", b"")

    result = inspect_file(workdir, relative)

    assert "nothing to inspect" in result["error"]


def test_renderer_unavailable_is_surfaced_not_swallowed(tmp_path, monkeypatch) -> None:
    """A missing rasterizer must read as 'I could not look', never as a
    successful inspection with no images — that is the exact shape that let
    an unseen source be described as seen."""

    def _unavailable(pdf_bytes: bytes) -> int:
        raise PdfRasterizeUnavailable("poppler is not installed")

    def _raise(pdf_bytes: bytes, *, dpi: int, max_pages: int, first_page: int = 1):
        raise PdfRasterizeUnavailable("poppler is not installed")

    monkeypatch.setattr("backend.core.wopi.pdf_preview.pdf_page_count", _unavailable)
    monkeypatch.setattr("backend.core.wopi.pdf_preview.rasterize_pdf_pages", _raise)
    workdir, relative = _session(tmp_path, "source.pdf", b"%PDF-1.4 fake")

    result = inspect_file(workdir, relative)

    assert "poppler" in result["error"]
    assert result.get("ok") is not True


def test_unreadable_pdf_reports_the_failure(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("backend.core.wopi.pdf_preview.pdf_page_count", lambda pdf_bytes: 2)

    def _raise(pdf_bytes: bytes, *, dpi: int, max_pages: int, first_page: int = 1):
        raise PdfRasterizeError("damaged xref")

    monkeypatch.setattr("backend.core.wopi.pdf_preview.rasterize_pdf_pages", _raise)
    workdir, relative = _session(tmp_path, "source.pdf", b"%PDF-1.4 fake")

    result = inspect_file(workdir, relative)

    assert "damaged xref" in result["error"]


def test_uno_unavailable_for_office_input_is_surfaced(tmp_path, monkeypatch) -> None:
    import backend.core.wopi.uno_client as uno_client

    def _raise(data: bytes, *, to_format: str, from_format: str) -> bytes:
        raise uno_client.UnoSidecarUnavailable("sidecar down")

    monkeypatch.setattr("backend.core.wopi.uno_client.convert", _raise)
    workdir, relative = _session(tmp_path, "template.docx", b"PK\x03\x04 fake")

    result = inspect_file(workdir, relative)

    assert "renderer unavailable" in result["error"]


class TestDecodeBudgets:
    """Tiny files must not be able to demand enormous decodes.

    Both are spec-legal input, not malformed data a parser would reject, and
    both decode inside the API process — so the bound has to be ours. A
    107KB 12000x8000 PNG measured a ~500MB resident spike before the image
    guard, and a 435-byte PDF can declare a 200x200in MediaBox that costs
    484M pixels per page at full DPI.
    """

    def test_oversized_image_is_refused_before_it_is_decoded(self, tmp_path, monkeypatch) -> None:
        from PIL import Image

        # Stage first: building the fixture PNG calls load() itself, and that
        # must not land in the counter.
        workdir, relative = _session(tmp_path, "bomb.png", _png_bytes(size=(12000, 8000), mode="L"))

        decoded: list[str] = []
        real_load = Image.Image.load

        def _tracking_load(self):  # noqa: ANN001 - patching a PIL method
            decoded.append("load")
            return real_load(self)

        monkeypatch.setattr(Image.Image, "load", _tracking_load)

        result = inspect_file(workdir, relative)

        assert "megapixel inspection limit" in result["error"]
        assert result.get("ok") is not True
        assert decoded == [], "pixels were decoded despite exceeding the budget"

    def test_budget_sits_below_pils_own_warn_threshold(self) -> None:
        """PIL only *warns* between MAX_IMAGE_PIXELS and 2x it, so our
        budget has to bite first or that whole range decodes unchecked."""
        from PIL import Image

        assert inspect_module._MAX_IMAGE_PIXELS < Image.MAX_IMAGE_PIXELS

    def test_normal_image_still_decodes(self, tmp_path) -> None:
        workdir, relative = _session(tmp_path, "photo.png", _png_bytes(size=(800, 600)))

        result = inspect_file(workdir, relative)

        assert result["ok"] is True
        assert result["pixel_size"] == [800, 600]

    def test_oversized_pdf_page_clamps_render_dpi(self, tmp_path, monkeypatch) -> None:
        import io

        from pypdf import PdfWriter

        captured: dict = {}
        _patch_pdf(monkeypatch, pages=1, captured=captured)

        writer = PdfWriter()
        writer.add_blank_page(width=14400, height=14400)  # 200x200in, spec max
        buffer = io.BytesIO()
        writer.write(buffer)
        workdir, relative = _session(tmp_path, "poster.pdf", buffer.getvalue())

        result = inspect_file(workdir, relative)

        rendered_pixels = (14400 / 72 * captured["dpi"]) ** 2
        assert rendered_pixels <= inspect_module._MAX_RENDER_PIXELS_PER_PAGE
        assert captured["dpi"] < inspect_module._RENDER_DPI
        # The agent judges layout from these pages; a soft render must say so.
        assert "DPI" in result["render_note"]

    def test_ordinary_pdf_page_renders_at_full_dpi(self, tmp_path, monkeypatch) -> None:
        import io

        from pypdf import PdfWriter

        captured: dict = {}
        _patch_pdf(monkeypatch, pages=1, captured=captured)

        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)  # US Letter
        buffer = io.BytesIO()
        writer.write(buffer)
        workdir, relative = _session(tmp_path, "letter.pdf", buffer.getvalue())

        result = inspect_file(workdir, relative)

        assert captured["dpi"] == inspect_module._RENDER_DPI
        assert "render_note" not in result

    def test_unreadable_geometry_falls_back_to_default_dpi(self, tmp_path) -> None:
        """Poppler, not this guard, decides whether a quirky PDF is valid."""
        dpi = inspect_module._safe_render_dpi(b"not a pdf at all", start=1, count=4)

        assert dpi == inspect_module._RENDER_DPI


def test_page_window_never_exceeds_the_loops_vision_cap() -> None:
    """The loop silently drops images past MAX_VISION_IMAGES. If the window
    grew past it, the extra pages would render, cost time, and vanish — and
    ``more_pages`` would tell the agent it had seen pages it never got."""
    from backend.core.agent.loop.vision import MAX_VISION_IMAGES

    assert inspect_module._MAX_INSPECT_PAGES == MAX_VISION_IMAGES


def test_caption_tells_the_model_not_to_claim_unseen_matches(tmp_path, monkeypatch) -> None:
    _patch_pdf(monkeypatch, pages=1)
    workdir, relative = _session(tmp_path, "source.pdf", b"%PDF-1.4 fake")

    caption = inspect_file(workdir, relative)["_vision_caption"]

    assert "looked at both" in caption
    assert "source.pdf" in caption
