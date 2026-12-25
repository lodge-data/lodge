from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.app_template_install_summary import AppTemplateInstallSummary


T = TypeVar("T", bound="AppTemplateInstallList")


@_attrs_define
class AppTemplateInstallList:
    """
    Attributes:
        installs (list[AppTemplateInstallSummary]):
    """

    installs: list[AppTemplateInstallSummary]
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        installs = []
        for installs_item_data in self.installs:
            installs_item = installs_item_data.to_dict()
            installs.append(installs_item)

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "installs": installs,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.app_template_install_summary import AppTemplateInstallSummary  # noqa: PLC0415

        d = dict(src_dict)
        installs = []
        _installs = d.pop("installs")
        for installs_item_data in _installs:
            installs_item = AppTemplateInstallSummary.from_dict(installs_item_data)

            installs.append(installs_item)

        app_template_install_list = cls(
            installs=installs,
        )

        app_template_install_list.additional_properties = d
        return app_template_install_list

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
