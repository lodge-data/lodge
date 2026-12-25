from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.file_answer import FileAnswer


T = TypeVar("T", bound="AppTemplateUpdateApplyFiles")


@_attrs_define
class AppTemplateUpdateApplyFiles:
    """An answer for every conflicted file, by path."""

    additional_properties: dict[str, FileAnswer] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:

        field_dict: dict[str, Any] = {}
        for prop_name, prop in self.additional_properties.items():
            field_dict[prop_name] = prop.to_dict()

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.file_answer import FileAnswer  # noqa: PLC0415

        d = dict(src_dict)
        app_template_update_apply_files = cls()

        additional_properties = {}
        for prop_name, prop_dict in d.items():
            additional_property = FileAnswer.from_dict(prop_dict)

            additional_properties[prop_name] = additional_property

        app_template_update_apply_files.additional_properties = additional_properties
        return app_template_update_apply_files

    @property
    def additional_keys(self) -> list[str]:
        return list(self.additional_properties.keys())

    def __getitem__(self, key: str) -> FileAnswer:
        return self.additional_properties[key]

    def __setitem__(self, key: str, value: FileAnswer) -> None:
        self.additional_properties[key] = value

    def __delitem__(self, key: str) -> None:
        del self.additional_properties[key]

    def __contains__(self, key: str) -> bool:
        return key in self.additional_properties
