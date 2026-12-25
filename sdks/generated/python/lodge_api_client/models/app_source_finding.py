from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="AppSourceFinding")


@_attrs_define
class AppSourceFinding:
    """One advisory observation about an app's saved source tree.

    Attributes:
        kind (str): What was found, for example lodge_theme_overridden, fixed_palette_color, custom_font_family,
            custom_gradient, fixed_tailwind_palette, or a project-structure problem.
        message (str): What is wrong and what to use instead.
        path (str): The source file the finding is about.
    """

    kind: str
    message: str
    path: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        kind = self.kind

        message = self.message

        path = self.path

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "kind": kind,
                "message": message,
                "path": path,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        kind = d.pop("kind")

        message = d.pop("message")

        path = d.pop("path")

        app_source_finding = cls(
            kind=kind,
            message=message,
            path=path,
        )

        app_source_finding.additional_properties = d
        return app_source_finding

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
