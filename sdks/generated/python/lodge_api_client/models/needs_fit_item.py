from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.needs_fit_item_definition import NeedsFitItemDefinition


T = TypeVar("T", bound="NeedsFitItem")


@_attrs_define
class NeedsFitItem:
    """
    Attributes:
        definition (NeedsFitItemDefinition): The complete template definition.
        kind (str): operation type, rule, function, agent task or pipeline.
        missing (list[str]):
        name (str):
    """

    definition: NeedsFitItemDefinition
    kind: str
    missing: list[str]
    name: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        definition = self.definition.to_dict()

        kind = self.kind

        missing = self.missing

        name = self.name

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "definition": definition,
                "kind": kind,
                "missing": missing,
                "name": name,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.needs_fit_item_definition import NeedsFitItemDefinition  # noqa: PLC0415

        d = dict(src_dict)
        definition = NeedsFitItemDefinition.from_dict(d.pop("definition"))

        kind = d.pop("kind")

        missing = cast(list[str], d.pop("missing"))

        name = d.pop("name")

        needs_fit_item = cls(
            definition=definition,
            kind=kind,
            missing=missing,
            name=name,
        )

        needs_fit_item.additional_properties = d
        return needs_fit_item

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
