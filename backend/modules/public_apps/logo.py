"""A published app's brand logo: one small image, inline, that loads nothing.

The sign-in page of a hosted app shows the logo above the app's name, to anyone
holding the link, before they sign in. So the logo travels inside the
publication's theme as a ``data:`` URL and never names another origin. A raster
logo must really be the PNG, JPEG or WebP it claims to be, and is re-encoded so
none of its metadata (camera, place, author) is published. An SVG logo is parsed
without DTDs or entities and rebuilt from an allowlist of drawing elements and
attributes, so no script, event handler, stylesheet, foreign content or external
reference survives, and what it costs to draw is bounded, so a small file cannot
expand into millions of shapes. The page also draws it as an image, where an SVG
can neither run script nor fetch anything.
"""

from __future__ import annotations

import base64
import binascii
import io
import re
import xml.etree.ElementTree as StdElementTree
from typing import Final

from defusedxml import ElementTree as SafeElementTree
from defusedxml.common import DefusedXmlException
from PIL import Image, UnidentifiedImageError

#: The most a logo may weigh, decoded. It is sent with every sign-in answer, so
#: it stays small.
MAX_LOGO_BYTES: Final = 64 * 1024
#: The most shapes an SVG logo may draw once its references are followed, and
#: how deeply its elements and references may nest.
MAX_SVG_WEIGHT: Final = 20_000
MAX_SVG_DEPTH: Final = 64
#: The largest raster logo, in pixels: a small file must not decode to a huge image.
MAX_RASTER_PIXELS: Final = 4096 * 4096

_SVG_NS: Final = "http://www.w3.org/2000/svg"
_XLINK_NS: Final = "http://www.w3.org/1999/xlink"
_RASTER_SIGNATURES: Final = {
    "image/png": lambda data: data.startswith(b"\x89PNG\r\n\x1a\n"),
    "image/jpeg": lambda data: data.startswith(b"\xff\xd8\xff"),
    "image/webp": lambda data: data[:4] == b"RIFF" and data[8:12] == b"WEBP",
}
_PIL_FORMATS: Final = {"image/png": "PNG", "image/jpeg": "JPEG", "image/webp": "WEBP"}
_DATA_URL: Final = re.compile(
    r"^data:(image/(?:png|jpeg|webp|svg\+xml));base64,([A-Za-z0-9+/]*={0,2})$"
)

#: Drawing elements a wordmark or mark needs. Anything else is dropped with
#: its content: script, style, foreignObject, image, animate, a, iframe...
_ELEMENTS: Final = frozenset(
    {
        "svg",
        "g",
        "defs",
        "symbol",
        "use",
        "title",
        "desc",
        "path",
        "rect",
        "circle",
        "ellipse",
        "line",
        "polyline",
        "polygon",
        "text",
        "tspan",
        "linearGradient",
        "radialGradient",
        "stop",
        "clipPath",
        "mask",
    }
)
#: Geometry and presentation attributes. Event handlers, ``style`` and any
#: attribute not named here are dropped.
_ATTRIBUTES: Final = frozenset(
    {
        "id",
        "class",
        "viewBox",
        "preserveAspectRatio",
        "width",
        "height",
        "x",
        "y",
        "x1",
        "y1",
        "x2",
        "y2",
        "cx",
        "cy",
        "r",
        "rx",
        "ry",
        "fx",
        "fy",
        "d",
        "points",
        "transform",
        "fill",
        "fill-opacity",
        "fill-rule",
        "clip-rule",
        "stroke",
        "stroke-width",
        "stroke-opacity",
        "stroke-linecap",
        "stroke-linejoin",
        "stroke-miterlimit",
        "stroke-dasharray",
        "stroke-dashoffset",
        "opacity",
        "color",
        "clip-path",
        "mask",
        "offset",
        "stop-color",
        "stop-opacity",
        "gradientUnits",
        "gradientTransform",
        "spreadMethod",
        "clipPathUnits",
        "maskUnits",
        "maskContentUnits",
        "font-family",
        "font-size",
        "font-weight",
        "font-style",
        "letter-spacing",
        "text-anchor",
        "dominant-baseline",
        "dx",
        "dy",
        "visibility",
        "display",
    }
)
_HREF_ATTRIBUTES: Final = frozenset({"href", f"{{{_XLINK_NS}}}href"})
# A reference to anything but a fragment of this same document, a CSS function
# that loads an image without url(), or a value that could carry markup, an
# escape or a scheme.
_UNSAFE_VALUE: Final = re.compile(
    r"url\s*\((?!\s*['\"]?#)|(?:image-set|image|cross-fade|element|src)\s*\("
    r"|[<>\\]|javascript:|data:|@import",
    re.I,
)
_FRAGMENT: Final = re.compile(r"^#[A-Za-z_][\w.-]{0,127}$")
_URL_FRAGMENT: Final = re.compile(r"url\(\s*['\"]?#([A-Za-z_][\w.-]{0,127})")


class InvalidLogo(ValueError):
    """The logo cannot be published as given."""


def validate_logo(raw: object) -> str:
    """The logo as the ``data:`` URL the host stores and serves.

    ``raw`` is SVG markup or a base64 ``data:`` URL of a PNG, JPEG, WebP or SVG
    image. Anything else, an outside URL included, is refused.
    """

    if not isinstance(raw, str) or not raw.strip():
        raise InvalidLogo("The logo must be SVG markup or a data: URL of an image.")
    # Base64 grows data by a third: refuse an oversized value before decoding it.
    if len(raw) > MAX_LOGO_BYTES * 4 // 3 + 64:
        raise InvalidLogo(f"The logo must be at most {MAX_LOGO_BYTES // 1024} KB.")
    text = raw.strip()
    if text.startswith("<"):
        return _svg_data_url(text.encode("utf-8"))
    match = _DATA_URL.fullmatch(text)
    if match is None:
        raise InvalidLogo(
            "The logo must be SVG markup or a base64 data: URL of a PNG, JPEG, WebP or SVG "
            "image. Outside URLs are not allowed."
        )
    content_type, encoded = match.groups()
    try:
        data = base64.b64decode(encoded, validate=True)
    except binascii.Error as exc:
        raise InvalidLogo("The logo's base64 data is malformed.") from exc
    if content_type == "image/svg+xml":
        return _svg_data_url(data)
    return _data_url(content_type, _clean_raster(content_type, data))


def _check_size(data: bytes) -> None:
    if not data:
        raise InvalidLogo("The logo is empty.")
    if len(data) > MAX_LOGO_BYTES:
        raise InvalidLogo(f"The logo must be at most {MAX_LOGO_BYTES // 1024} KB.")


def _data_url(content_type: str, data: bytes) -> str:
    return f"data:{content_type};base64,{base64.b64encode(data).decode('ascii')}"


def _clean_raster(content_type: str, data: bytes) -> bytes:
    """The image re-encoded without metadata, after checking it is what it claims."""

    _check_size(data)
    kind = content_type.split("/")[1].upper()
    if not _RASTER_SIGNATURES[content_type](data):
        raise InvalidLogo(f"The logo is not a {kind} image.")
    try:
        image = Image.open(io.BytesIO(data), formats=[_PIL_FORMATS[content_type]])
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise InvalidLogo(f"The logo is not a readable {kind} image.") from exc
    with image:
        width, height = image.size
        if width * height > MAX_RASTER_PIXELS:
            raise InvalidLogo("The logo must be at most 4096 by 4096 pixels.")
        out = io.BytesIO()
        try:
            # Saving writes only the pixels: EXIF, XMP and text chunks are not
            # passed on. A JPEG keeps its own quantization, so it does not degrade.
            if content_type == "image/jpeg":
                image.save(out, format="JPEG", quality="keep")
            elif content_type == "image/webp":
                image.save(out, format="WEBP", quality=90)
            else:
                image.save(out, format="PNG", optimize=True)
        except (OSError, ValueError) as exc:
            raise InvalidLogo(f"The logo is not a readable {kind} image.") from exc
    clean = out.getvalue()
    _check_size(clean)
    return clean


def _svg_data_url(markup: bytes) -> str:
    _check_size(markup)
    try:
        root = SafeElementTree.fromstring(markup, forbid_dtd=True)
    except (StdElementTree.ParseError, DefusedXmlException) as exc:
        raise InvalidLogo("The SVG logo could not be read as XML.") from exc
    if root.tag != f"{{{_SVG_NS}}}svg":
        raise InvalidLogo("The SVG logo must be an <svg> element in the SVG namespace.")
    _sanitize(root)
    if not any(child.tag != "title" for child in root.iter() if child is not root):
        raise InvalidLogo("The SVG logo draws nothing once unsafe content is removed.")
    _check_drawing_cost(root)
    # Every kept element is SVG and every kept attribute plain, so the one
    # namespace is declared on the root rather than through ElementTree's
    # process-wide prefix registry.
    root.set("xmlns", _SVG_NS)
    clean = StdElementTree.tostring(root, encoding="utf-8", xml_declaration=False)
    _check_size(clean)
    return _data_url("image/svg+xml", clean)


def _local_name(tag: object) -> str | None:
    """An SVG element's name, or None for anything outside the SVG namespace."""
    if not isinstance(tag, str) or not tag.startswith(f"{{{_SVG_NS}}}"):
        return None
    return tag[len(_SVG_NS) + 2 :]


def _sanitize(root: StdElementTree.Element) -> None:
    """Keep only allowlisted elements and attributes, walking without recursion.

    Kept elements are renamed to their plain SVG names. A link is kept only as
    a same-document ``#fragment``, written as plain ``href``. Nesting deeper
    than :data:`MAX_SVG_DEPTH` is refused.
    """

    pending = [(root, 0)]
    while pending:
        element, depth = pending.pop()
        if depth > MAX_SVG_DEPTH:
            raise InvalidLogo("The SVG logo nests its shapes too deeply.")
        element.tag = _local_name(element.tag) or element.tag
        for name in list(element.attrib):
            value = element.attrib.pop(name)
            if name in _HREF_ATTRIBUTES:
                if _FRAGMENT.fullmatch(value.strip()):
                    element.attrib["href"] = value.strip()
            elif name in _ATTRIBUTES and not _UNSAFE_VALUE.search(value):
                element.attrib[name] = value
        for child in list(element):
            if _local_name(child.tag) in _ELEMENTS:
                pending.append((child, depth + 1))
            else:
                element.remove(child)


def _check_drawing_cost(root: StdElementTree.Element) -> None:
    """Refuse an SVG whose references multiply what it draws.

    Each element weighs one, plus its children, plus what it draws by reference:
    the target of ``<use>`` or of a gradient's ``href``, and any ``url(#id)``
    paint, clip or mask. A reference cycle, a chain of elements and references
    deeper than twice :data:`MAX_SVG_DEPTH`, or a total above
    :data:`MAX_SVG_WEIGHT` is refused,
    so a few hundred bytes of nested ``<use>`` cannot expand into millions of
    shapes in every viewer's browser.
    """

    by_id = {element.attrib["id"]: element for element in root.iter() if "id" in element.attrib}
    weights: dict[int, int] = {}
    visiting: set[int] = set()

    def references(element: StdElementTree.Element) -> list[StdElementTree.Element]:
        names = [element.attrib["href"][1:]] if "href" in element.attrib else []
        for name, value in element.attrib.items():
            if name not in {"id", "href"}:
                names.extend(_URL_FRAGMENT.findall(value))
        return [by_id[name] for name in names if name in by_id]

    def weigh(element: StdElementTree.Element, depth: int) -> int:
        key = id(element)
        if key in weights:
            return weights[key]
        if key in visiting:
            raise InvalidLogo("The SVG logo refers to itself in a loop.")
        if depth > 2 * MAX_SVG_DEPTH:
            raise InvalidLogo("The SVG logo nests its references too deeply.")
        visiting.add(key)
        total = 1
        for part in [*element, *references(element)]:
            total += weigh(part, depth + 1)
            if total > MAX_SVG_WEIGHT:
                raise InvalidLogo("The SVG logo draws too many shapes.")
        visiting.discard(key)
        weights[key] = total
        return total

    weigh(root, 0)


__all__ = ["MAX_LOGO_BYTES", "MAX_SVG_WEIGHT", "InvalidLogo", "validate_logo"]
