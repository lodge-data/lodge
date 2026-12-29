from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar

from attrs import define as _attrs_define

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.app_build_request_theme import AppBuildRequestTheme


T = TypeVar("T", bound="AppBuildRequest")


@_attrs_define
class AppBuildRequest:
    """
    Attributes:
        revision (int): The exact saved Main revision to build.
        theme (AppBuildRequestTheme | Unset): How the published app is themed: {mode, tone, tokens, default_appearance,
            logo, favicon}. mode 'system' (the default for new publications) uses Lodge's own palette and lets each viewer
            switch between light and dark; it carries no tokens. Its default_appearance decides what a viewer who has not
            switched sees, on the app and its sign-in page: 'system' (the default) follows their device, 'light' or 'dark'
            opens in that mode. A viewer's own switch always wins. mode 'light' or 'dark' pins the app to that mode with no
            switch, and tokens (CSS custom properties such as --primary) then override Lodge's palette, for example with the
            tenant's brand colors; a pinned theme's default_appearance must be 'system'. tone is 'neutral' or 'warm'. logo
            is the app's brand logo, shown above its name on the sign-in page; favicon is the browser tab icon shown on both
            the sign-in page and the loaded app. Each accepts SVG markup or a base64 data: URL of a PNG, JPEG, WebP or SVG
            image, at most 64 KB. SVG is cleaned of scripts, styles and external references and may not draw more than a
            bounded number of shapes, images are re-encoded without their metadata, and outside URLs are refused. The logo
            is shown only on the sign-in page, not in the app's manifest; favicon is carried in both. The theme is complete
            on each publish: omit logo or favicon to publish without it.
    """

    revision: int
    theme: AppBuildRequestTheme | Unset = UNSET

    def to_dict(self) -> dict[str, Any]:
        revision = self.revision

        theme: dict[str, Any] | Unset = UNSET
        if not isinstance(self.theme, Unset):
            theme = self.theme.to_dict()

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "revision": revision,
            }
        )
        if theme is not UNSET:
            field_dict["theme"] = theme

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.app_build_request_theme import AppBuildRequestTheme  # noqa: PLC0415

        d = dict(src_dict)
        revision = d.pop("revision")

        _theme = d.pop("theme", UNSET)
        theme: AppBuildRequestTheme | Unset
        if isinstance(_theme, Unset):
            theme = UNSET
        else:
            theme = AppBuildRequestTheme.from_dict(_theme)

        app_build_request = cls(
            revision=revision,
            theme=theme,
        )

        return app_build_request
