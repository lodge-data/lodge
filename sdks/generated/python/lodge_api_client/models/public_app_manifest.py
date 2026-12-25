from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.public_app_access import PublicAppAccess
    from ..models.public_app_badge_read import PublicAppBadgeRead
    from ..models.public_app_bundle_ref import PublicAppBundleRef
    from ..models.public_app_manifest_theme import PublicAppManifestTheme
    from ..models.public_app_route import PublicAppRoute


T = TypeVar("T", bound="PublicAppManifest")


@_attrs_define
class PublicAppManifest:
    """
    Attributes:
        access (PublicAppAccess): Who may open the app, and where its users sign in.
        bundle (PublicAppBundleRef):
        css (str):
        name (str):
        operation_routes (list[PublicAppRoute]):
        revision (int):
        routes (list[PublicAppRoute]):
        theme (PublicAppManifestTheme):
        badge (None | PublicAppBadgeRead | Unset):
    """

    access: PublicAppAccess
    bundle: PublicAppBundleRef
    css: str
    name: str
    operation_routes: list[PublicAppRoute]
    revision: int
    routes: list[PublicAppRoute]
    theme: PublicAppManifestTheme
    badge: None | PublicAppBadgeRead | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.public_app_badge_read import PublicAppBadgeRead  # noqa: PLC0415

        access = self.access.to_dict()

        bundle = self.bundle.to_dict()

        css = self.css

        name = self.name

        operation_routes = []
        for operation_routes_item_data in self.operation_routes:
            operation_routes_item = operation_routes_item_data.to_dict()
            operation_routes.append(operation_routes_item)

        revision = self.revision

        routes = []
        for routes_item_data in self.routes:
            routes_item = routes_item_data.to_dict()
            routes.append(routes_item)

        theme = self.theme.to_dict()

        badge: dict[str, Any] | None | Unset
        if isinstance(self.badge, Unset):
            badge = UNSET
        elif isinstance(self.badge, PublicAppBadgeRead):
            badge = self.badge.to_dict()
        else:
            badge = self.badge

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "access": access,
                "bundle": bundle,
                "css": css,
                "name": name,
                "operation_routes": operation_routes,
                "revision": revision,
                "routes": routes,
                "theme": theme,
            }
        )
        if badge is not UNSET:
            field_dict["badge"] = badge

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.public_app_access import PublicAppAccess  # noqa: PLC0415
        from ..models.public_app_badge_read import PublicAppBadgeRead  # noqa: PLC0415
        from ..models.public_app_bundle_ref import PublicAppBundleRef  # noqa: PLC0415
        from ..models.public_app_manifest_theme import PublicAppManifestTheme  # noqa: PLC0415
        from ..models.public_app_route import PublicAppRoute  # noqa: PLC0415

        d = dict(src_dict)
        access = PublicAppAccess.from_dict(d.pop("access"))

        bundle = PublicAppBundleRef.from_dict(d.pop("bundle"))

        css = d.pop("css")

        name = d.pop("name")

        operation_routes = []
        _operation_routes = d.pop("operation_routes")
        for operation_routes_item_data in _operation_routes:
            operation_routes_item = PublicAppRoute.from_dict(operation_routes_item_data)

            operation_routes.append(operation_routes_item)

        revision = d.pop("revision")

        routes = []
        _routes = d.pop("routes")
        for routes_item_data in _routes:
            routes_item = PublicAppRoute.from_dict(routes_item_data)

            routes.append(routes_item)

        theme = PublicAppManifestTheme.from_dict(d.pop("theme"))

        def _parse_badge(data: object) -> None | PublicAppBadgeRead | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                badge_type_0 = PublicAppBadgeRead.from_dict(data)

                return badge_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | PublicAppBadgeRead | Unset, data)

        badge = _parse_badge(d.pop("badge", UNSET))

        public_app_manifest = cls(
            access=access,
            bundle=bundle,
            css=css,
            name=name,
            operation_routes=operation_routes,
            revision=revision,
            routes=routes,
            theme=theme,
            badge=badge,
        )

        public_app_manifest.additional_properties = d
        return public_app_manifest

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
