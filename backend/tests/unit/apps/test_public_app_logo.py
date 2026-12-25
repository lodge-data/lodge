"""A published app's brand logo is inline, small, and loads or runs nothing."""

from __future__ import annotations

import base64
import io

import pytest
from PIL import Image

from backend.modules.public_apps.content import (
    InvalidPublicAppContent,
    stored_logo,
    validate_theme,
)
from backend.modules.public_apps.logo import (
    MAX_LOGO_BYTES,
    MAX_SVG_WEIGHT,
    InvalidLogo,
    validate_logo,
)

_WORDMARK = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 24" width="120" height="24">'
    '<title>ACME</title><path d="M0 0h10v24H0z" fill="currentColor"/></svg>'
)
_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def _image(fmt: str, size: tuple[int, int] = (8, 4), **save: object) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, (200, 30, 60)).save(out, format=fmt, **save)
    return out.getvalue()


def _raster_url(content_type: str, data: bytes) -> str:
    return f"data:{content_type};base64," + base64.b64encode(data).decode()


def _svg(body: str) -> str:
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1">{body}</svg>'


def _decoded(data_url: str) -> bytes:
    prefix, encoded = data_url.split(",", 1)
    assert prefix.endswith(";base64")
    return base64.b64decode(encoded)


def _svg_data_url(markup: str) -> str:
    return "data:image/svg+xml;base64," + base64.b64encode(markup.encode()).decode()


def test_svg_markup_is_stored_as_an_inline_svg_image() -> None:
    logo = validate_logo(_WORDMARK)

    assert logo.startswith("data:image/svg+xml;base64,")
    svg = _decoded(logo).decode()
    assert 'viewBox="0 0 120 24"' in svg
    assert "<title>ACME</title>" in svg
    assert 'fill="currentColor"' in svg


def test_an_svg_data_url_is_cleaned_like_markup() -> None:
    assert validate_logo(_svg_data_url(_WORDMARK)) == validate_logo(_WORDMARK)


@pytest.mark.parametrize(
    ("markup", "removed"),
    [
        ('<script>alert(1)</script><path d="M0 0h1v1z"/>', "script"),
        ('<path d="M0 0h1v1z" onclick="alert(1)"/>', "onclick"),
        ('<path d="M0 0h1v1z" onload="alert(1)"/>', "onload"),
        ('<style>@import url(https://evil.example/x.css);</style><path d="M0 0h1v1z"/>', "evil"),
        ('<foreignObject><div>x</div></foreignObject><path d="M0 0h1v1z"/>', "foreignObject"),
        ('<image href="https://evil.example/a.png"/><path d="M0 0h1v1z"/>', "evil"),
        ('<use href="https://evil.example/a.svg#x"/><path d="M0 0h1v1z"/>', "evil"),
        (
            '<use xmlns:xlink="http://www.w3.org/1999/xlink" xlink:href="javascript:alert(1)"/>'
            '<path d="M0 0h1v1z"/>',
            "javascript",
        ),
        ('<path d="M0 0h1v1z" fill="url(https://evil.example/p.svg#g)"/>', "evil"),
        ('<path d="M0 0h1v1z" style="fill:url(https://evil.example/x)"/>', "evil"),
        ('<path d="M0 0h1v1z" mask="image-set(&quot;https://evil.example/a.png&quot;)"/>', "evil"),
        ('<path d="M0 0h1v1z" fill="cross-fade(&quot;https://evil.example/a.png&quot;)"/>', "evil"),
        ('<a href="https://evil.example"><path d="M0 0h1v1z"/></a><path d="M0 0h1v1z"/>', "evil"),
        (
            '<animate attributeName="href" to="javascript:alert(1)"/><path d="M0 0h1v1z"/>',
            "animate",
        ),
    ],
)
def test_svg_loses_script_handlers_styles_and_external_references(
    markup: str, removed: str
) -> None:
    raw = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1">{markup}</svg>'

    svg = _decoded(validate_logo(raw)).decode()

    assert removed not in svg
    assert "<path" in svg or "path " in svg


def test_svg_keeps_internal_references() -> None:
    raw = (
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        'viewBox="0 0 1 1"><defs><linearGradient id="g"><stop offset="0" stop-color="#000"/>'
        '</linearGradient><path id="p" d="M0 0h1v1z"/></defs>'
        '<use xlink:href="#p" fill="url(#g)"/></svg>'
    )

    svg = _decoded(validate_logo(raw)).decode()

    assert 'fill="url(#g)"' in svg
    # An xlink:href is written as plain href, so no namespace prefix is invented.
    assert '<use href="#p"' in svg
    assert "xlink" not in svg and "ns0" not in svg


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "",
        "   ",
        42,
        "https://cdn.example/logo.png",
        "//cdn.example/logo.svg",
        "data:image/png,rawbytes",
        "data:text/html;base64,PHNjcmlwdD4=",
        "data:image/gif;base64,R0lGODlhAQABAAAAACw=",
        "data:image/png;base64,not base64!",
        "data:image/png;base64," + base64.b64encode(b"GIF89a not a png").decode(),
        "data:image/jpeg;base64," + base64.b64encode(_PNG).decode(),
        "<html><body>x</body></html>",
        '<svg viewBox="0 0 1 1"><path d="M0 0h1v1z"/></svg>',
        '<!DOCTYPE svg [<!ENTITY x "y">]><svg xmlns="http://www.w3.org/2000/svg">&x;</svg>',
        '<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
        "<svg xmlns='http://www.w3.org/2000/svg'><path",
    ],
)
def test_unsafe_or_unreadable_logos_are_refused(raw: object) -> None:
    with pytest.raises(InvalidLogo):
        validate_logo(raw)


@pytest.mark.parametrize(
    ("content_type", "fmt"),
    [("image/png", "PNG"), ("image/jpeg", "JPEG"), ("image/webp", "WEBP")],
)
def test_raster_logos_are_kept_as_the_image_they_are(content_type: str, fmt: str) -> None:
    logo = validate_logo(_raster_url(content_type, _image(fmt)))

    assert logo.startswith(f"data:{content_type};base64,")
    with Image.open(io.BytesIO(_decoded(logo))) as image:
        assert (image.format, image.size) == (fmt, (8, 4))


@pytest.mark.parametrize(
    ("content_type", "data"),
    [
        # The right signature, but no image behind it.
        ("image/png", _PNG),
        ("image/jpeg", b"\xff\xd8\xff\xe0" + b"0" * 16),
        ("image/webp", b"RIFF\x10\x00\x00\x00WEBPVP8 "),
    ],
)
def test_raster_logos_that_cannot_be_decoded_are_refused(content_type: str, data: bytes) -> None:
    with pytest.raises(InvalidLogo, match="readable"):
        validate_logo(_raster_url(content_type, data))


def test_raster_metadata_is_not_published() -> None:
    exif = Image.Exif()
    exif[0x013B] = "Jane Example"  # Artist
    exif[0x8825] = {2: (43.0, 4.0, 0.0)}  # GPS latitude
    jpeg = _image("JPEG", exif=exif.tobytes())
    assert b"Jane Example" in jpeg

    cleaned = _decoded(validate_logo(_raster_url("image/jpeg", jpeg)))

    assert b"Jane Example" not in cleaned
    with Image.open(io.BytesIO(cleaned)) as image:
        assert not image.getexif()


def test_a_raster_logo_that_decodes_to_a_huge_image_is_refused() -> None:
    # A one-color PNG compresses to a few KB however many pixels it holds.
    out = io.BytesIO()
    Image.new("1", (5000, 4000)).save(out, format="PNG", optimize=True)
    huge = out.getvalue()
    assert len(huge) < MAX_LOGO_BYTES

    with pytest.raises(InvalidLogo, match="4096"):
        validate_logo(_raster_url("image/png", huge))


def test_logos_over_the_size_limit_are_refused() -> None:
    big_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * MAX_LOGO_BYTES
    with pytest.raises(InvalidLogo, match="KB"):
        validate_logo("data:image/png;base64," + base64.b64encode(big_png).decode())
    padded = _WORDMARK.replace("<title>", "<title>" + "x" * MAX_LOGO_BYTES)
    with pytest.raises(InvalidLogo, match="KB"):
        validate_logo(padded)


def test_the_theme_carries_the_cleaned_logo_for_any_mode() -> None:
    system = validate_theme({"mode": "system", "default_appearance": "light", "logo": _WORDMARK})
    pinned = validate_theme({"mode": "dark", "logo": _WORDMARK})

    assert system["logo"] == validate_logo(_WORDMARK)
    assert system["default_appearance"] == "light"
    assert pinned["logo"] == validate_logo(_WORDMARK)
    assert stored_logo(pinned) == pinned["logo"]
    # No logo, or an explicit null, publishes without one.
    assert "logo" not in validate_theme({"mode": "system"})
    assert "logo" not in validate_theme({"mode": "system", "logo": None})
    assert stored_logo({"mode": "system"}) is None
    assert stored_logo({"mode": "system", "logo": "https://cdn.example/a.png"}) is None


def test_a_bad_logo_refuses_the_whole_theme() -> None:
    with pytest.raises(InvalidPublicAppContent, match="Outside URLs"):
        validate_theme({"mode": "system", "logo": "https://cdn.example/logo.png"})


def test_svg_references_that_multiply_its_shapes_are_refused() -> None:
    """A few hundred bytes of nested <use> would draw 10**8 shapes in every browser."""
    levels = ['<path id="l0" d="M0 0h1v1z"/>']
    for level in range(1, 9):
        uses = "".join(f'<use href="#l{level - 1}"/>' for _ in range(10))
        levels.append(f'<g id="l{level}">{uses}</g>')
    bomb = _svg("<defs>" + "".join(levels) + '</defs><use href="#l8"/>')
    assert len(bomb) < 2048

    with pytest.raises(InvalidLogo, match="too many shapes"):
        validate_logo(bomb)


def test_masks_count_toward_what_an_svg_draws() -> None:
    heavy = "".join('<rect width="1" height="1"/>' for _ in range(400))
    copies = MAX_SVG_WEIGHT // 400 + 1
    masked = "".join('<path d="M0 0h1v1z" mask="url(#m)"/>' for _ in range(copies))

    with pytest.raises(InvalidLogo, match="too many shapes"):
        validate_logo(_svg(f'<defs><mask id="m">{heavy}</mask></defs>{masked}'))


def test_an_svg_whose_references_loop_is_refused() -> None:
    looped = _svg('<g id="a"><use href="#b"/></g><g id="b"><use href="#a"/></g>')

    with pytest.raises(InvalidLogo, match="loop"):
        validate_logo(looped)


def test_an_svg_nested_too_deeply_is_refused_without_a_crash() -> None:
    deep = _svg("<g>" * 5000 + '<path d="M0 0h1v1z"/>' + "</g>" * 5000)

    with pytest.raises(InvalidLogo, match="too deeply"):
        validate_logo(deep)


def test_a_logo_reusing_a_shape_a_few_times_is_kept() -> None:
    reused = _svg(
        '<defs><path id="dot" d="M0 0h1v1z"/></defs>'
        + "".join(f'<use href="#dot" x="{index}"/>' for index in range(20))
    )

    assert _decoded(validate_logo(reused)).decode().count("<use ") == 20
