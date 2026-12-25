from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.editable_parameter_field import EditableParameterField
    from ..models.editable_target_property import EditableTargetProperty


T = TypeVar("T", bound="EditableSurface")


@_attrs_define
class EditableSurface:
    """
    Attributes:
        parameters (list[EditableParameterField]):
        target_properties (list[EditableTargetProperty]):
    """

    parameters: list[EditableParameterField]
    target_properties: list[EditableTargetProperty]
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        parameters = []
        for parameters_item_data in self.parameters:
            parameters_item = parameters_item_data.to_dict()
            parameters.append(parameters_item)

        target_properties = []
        for target_properties_item_data in self.target_properties:
            target_properties_item = target_properties_item_data.to_dict()
            target_properties.append(target_properties_item)

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "parameters": parameters,
                "target_properties": target_properties,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.editable_parameter_field import EditableParameterField  # noqa: PLC0415
        from ..models.editable_target_property import EditableTargetProperty  # noqa: PLC0415

        d = dict(src_dict)
        parameters = []
        _parameters = d.pop("parameters")
        for parameters_item_data in _parameters:
            parameters_item = EditableParameterField.from_dict(parameters_item_data)

            parameters.append(parameters_item)

        target_properties = []
        _target_properties = d.pop("target_properties")
        for target_properties_item_data in _target_properties:
            target_properties_item = EditableTargetProperty.from_dict(target_properties_item_data)

            target_properties.append(target_properties_item)

        editable_surface = cls(
            parameters=parameters,
            target_properties=target_properties,
        )

        editable_surface.additional_properties = d
        return editable_surface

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
