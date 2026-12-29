from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="PublicAppPublishRequestTheme")


@_attrs_define
class PublicAppPublishRequestTheme:
    """How the published app is themed: {mode, tone, tokens, default_appearance, logo, favicon}. mode 'system' (the default
    for new publications) uses Lodge's own palette and lets each viewer switch between light and dark; it carries no
    tokens. Its default_appearance decides what a viewer who has not switched sees, on the app and its sign-in page:
    'system' (the default) follows their device, 'light' or 'dark' opens in that mode. A viewer's own switch always
    wins. mode 'light' or 'dark' pins the app to that mode with no switch, and tokens (CSS custom properties such as
    --primary) then override Lodge's palette, for example with the tenant's brand colors; a pinned theme's
    default_appearance must be 'system'. tone is 'neutral' or 'warm'. logo is the app's brand logo, shown above its name
    on the sign-in page; favicon is the browser tab icon shown on both the sign-in page and the loaded app. Each accepts
    SVG markup or a base64 data: URL of a PNG, JPEG, WebP or SVG image, at most 64 KB. SVG is cleaned of scripts, styles
    and external references and may not draw more than a bounded number of shapes, images are re-encoded without their
    metadata, and outside URLs are refused. The logo is shown only on the sign-in page, not in the app's manifest;
    favicon is carried in both. The theme is complete on each publish: omit logo or favicon to publish without it.

    """

    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        public_app_publish_request_theme = cls()

        public_app_publish_request_theme.additional_properties = d
        return public_app_publish_request_theme

    @property
    def additional_keys(self) -> list[str]:
        return list(self.additional_properties.keys())

    def __getitem__(self, key: str) -> Any:
        return self.additional_properties[key]

    def __setitem__(self, key: str, value: Any) -> None:
        self.additional_properties[key] = value

    def __delitem__(self, key: str) -> None:
        del self.additional_properties[key]

    def __contains__(self, key: str) -> bool:
        return key in self.additional_properties
