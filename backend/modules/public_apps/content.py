"""What a publisher may upload as a public app: the bundle, its CSS and its theme.

Every value here was produced in the publisher's browser, so each is bounded and
checked before it is stored and served to anonymous visitors.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal, get_args

from backend.modules.public_apps.logo import InvalidLogo, validate_logo

#: The App Workspace compiler refuses JavaScript plus CSS larger than this
#: (``MAX_OUTPUT_BYTES`` in appCompiler.ts); a published app keeps the same cap.
MAX_BUNDLE_BYTES = 20 * 1024 * 1024
MAX_THEME_TOKENS = 64
MAX_THEME_VALUE_CHARS = 512
_THEME_TOKEN_NAME = re.compile(r"^--[a-z0-9-]{1,64}$")
# A theme value is a CSS value: no declaration or block breaks, no markup, no
# escapes, no remote resources, no control characters.
_THEME_VALUE_FORBIDDEN = re.compile(r"[;{}<>\\\x00-\x1f\x7f]|url\s*\(|@import", re.IGNORECASE)


THEME_FIELD_DESCRIPTION = (
    "How the published app is themed: {mode, tone, tokens, default_appearance, logo, favicon}. "
    "mode 'system' (the default for new publications) uses Lodge's own palette and lets each "
    "viewer switch between light and dark; it carries no tokens. Its default_appearance decides "
    "what a viewer who has not switched sees, on the app and its sign-in page: 'system' (the "
    "default) follows their device, 'light' or 'dark' opens in that mode. A viewer's own "
    "switch always wins. mode 'light' or 'dark' pins the app to that mode with no switch, "
    "and tokens (CSS custom properties such as --primary) then override Lodge's palette, for "
    "example with the tenant's brand colors; a pinned theme's default_appearance must be "
    "'system'. tone is 'neutral' or 'warm'. logo is the app's brand logo, shown above its "
    "name on the sign-in page; favicon is the browser tab icon shown on both the sign-in page "
    "and the loaded app. Each accepts SVG markup or a base64 data: URL of a PNG, JPEG, WebP or "
    "SVG image, at most 64 KB. SVG is cleaned of scripts, styles and external references and "
    "may not draw more than a bounded number of shapes, images are re-encoded without their "
    "metadata, and outside URLs are refused. The logo is shown only on the sign-in page, not "
    "in the app's manifest; favicon is carried in both. The theme is complete on each publish: "
    "omit logo or favicon to publish without it."
)


class InvalidPublicAppContent(ValueError):
    """The uploaded app cannot be published as given."""


@dataclass(frozen=True)
class PublicAppContent:
    javascript: bytes
    css: str
    theme: dict[str, Any]


def validate_content(*, javascript: str, css: str, theme: Any) -> PublicAppContent:
    if not javascript.strip():
        raise InvalidPublicAppContent("The app bundle is empty.")
    encoded = javascript.encode("utf-8")
    if len(encoded) + len(css.encode("utf-8")) > MAX_BUNDLE_BYTES:
        raise InvalidPublicAppContent(f"The app bundle exceeds {MAX_BUNDLE_BYTES} bytes.")
    if encoded.lstrip()[:1] == b"<":
        # The compiler emits an ES module; markup is never a bundle.
        raise InvalidPublicAppContent("The app bundle is not JavaScript.")
    return PublicAppContent(javascript=encoded, css=css, theme=validate_theme(theme))


#: ``system`` follows each viewer's light or dark preference with Lodge's own
#: palette, resolved by the public host at view time. ``light`` and ``dark``
#: pin the app to one mode, optionally with the publisher's token values.
ThemeMode = Literal["system", "light", "dark"]
THEME_MODES = frozenset(get_args(ThemeMode))


def validate_theme(raw: Any) -> dict[str, Any]:
    """The theme the public host applies to the app frame.

    One set of token values belongs to one mode, so a ``system`` theme carries
    none: the host supplies Lodge's light or dark palette for the viewer. Only a
    ``system`` theme carries a default appearance; a pinned one already decides
    light or dark.
    """

    if not isinstance(raw, dict):
        raise InvalidPublicAppContent("The app theme must be an object.")
    unknown = set(raw) - {"mode", "tone", "tokens", "default_appearance", "logo", "favicon"}
    if unknown:
        raise InvalidPublicAppContent(f"Unknown theme fields: {sorted(unknown)}")
    mode = raw.get("mode")
    tone = raw.get("tone", "neutral")
    tokens = raw.get("tokens", {})
    # What a viewer who has not switched sees first: ``system`` follows their
    # device, ``light`` or ``dark`` opens in that mode and still lets them switch.
    default_appearance = raw.get("default_appearance", "system")
    if not isinstance(mode, str) or mode not in THEME_MODES:
        raise InvalidPublicAppContent("The theme mode must be system, light or dark.")
    if not isinstance(tone, str) or tone not in {"neutral", "warm"}:
        raise InvalidPublicAppContent("The theme tone must be neutral or warm.")
    if not isinstance(default_appearance, str) or default_appearance not in THEME_MODES:
        raise InvalidPublicAppContent("The default appearance must be system, light or dark.")
    if mode != "system" and default_appearance != "system":
        raise InvalidPublicAppContent(
            "A theme pinned to light or dark has no default appearance; use mode system "
            "to choose what viewers see first and let them switch."
        )
    if not isinstance(tokens, dict) or len(tokens) > MAX_THEME_TOKENS:
        raise InvalidPublicAppContent(f"The theme may name at most {MAX_THEME_TOKENS} tokens.")
    if mode == "system" and tokens:
        raise InvalidPublicAppContent(
            "A system theme follows each viewer with Lodge's palette and cannot set tokens; "
            "pin the theme to light or dark to keep custom colors."
        )
    clean: dict[str, str] = {}
    for name, value in tokens.items():
        if not isinstance(name, str) or not _THEME_TOKEN_NAME.fullmatch(name):
            raise InvalidPublicAppContent(f"Theme token {name!r} is not a CSS custom property.")
        if (
            not isinstance(value, str)
            or len(value) > MAX_THEME_VALUE_CHARS
            or _THEME_VALUE_FORBIDDEN.search(value)
        ):
            raise InvalidPublicAppContent(f"Theme token {name} has an unsafe value.")
        clean[name] = value
    theme: dict[str, Any] = {"mode": mode, "tone": tone, "tokens": clean}
    if mode == "system":
        theme["default_appearance"] = default_appearance
    if raw.get("logo") is not None:
        try:
            theme["logo"] = validate_logo(raw["logo"])
        except InvalidLogo as exc:
            raise InvalidPublicAppContent(str(exc)) from exc
    if raw.get("favicon") is not None:
        try:
            theme["favicon"] = validate_logo(raw["favicon"])
        except InvalidLogo as exc:
            raise InvalidPublicAppContent(str(exc)) from exc
    return theme


def stored_theme_mode(theme: dict[str, Any]) -> ThemeMode:
    """A stored theme's mode; one without a pinned mode follows the viewer."""
    mode = theme.get("mode")
    if mode == "light" or mode == "dark":
        return mode
    return "system"


def stored_logo(theme: dict[str, Any]) -> str | None:
    """The stored logo's data: URL, or None when the publication has none."""
    logo = theme.get("logo")
    return logo if isinstance(logo, str) and logo.startswith("data:image/") else None


def stored_favicon(theme: dict[str, Any]) -> str | None:
    """The stored browser favicon's data: URL, or None when the publication uses Lodge's default."""
    favicon = theme.get("favicon")
    return favicon if isinstance(favicon, str) and favicon.startswith("data:image/") else None


def stored_default_appearance(theme: dict[str, Any]) -> ThemeMode:
    """What a viewer sees before switching. Pinned themes, and themes stored before
    the default existed, carry none: the viewer's device decides."""
    default = theme.get("default_appearance")
    if default == "light" or default == "dark":
        return default
    return "system"


__all__ = [
    "MAX_BUNDLE_BYTES",
    "THEME_MODES",
    "InvalidPublicAppContent",
    "PublicAppContent",
    "THEME_FIELD_DESCRIPTION",
    "ThemeMode",
    "stored_default_appearance",
    "stored_favicon",
    "stored_logo",
    "stored_theme_mode",
    "validate_content",
    "validate_theme",
]
