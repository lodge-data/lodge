from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.editable_parameter_field_schema_fragment import EditableParameterFieldSchemaFragment


T = TypeVar("T", bound="EditableParameterField")


@_attrs_define
class EditableParameterField:
    """
    Attributes:
        label (str):
        name (str):
        readonly (bool):
        schema_fragment (EditableParameterFieldSchemaFragment):
        resolved_entity_name (None | str | Unset):
        value (Any | Unset):
    """

    label: str
    name: str
    readonly: bool
    schema_fragment: EditableParameterFieldSchemaFragment
    resolved_entity_name: None | str | Unset = UNSET
    value: Any | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        label = self.label

        name = self.name

        readonly = self.readonly

        schema_fragment = self.schema_fragment.to_dict()

        resolved_entity_name: None | str | Unset
        if isinstance(self.resolved_entity_name, Unset):
            resolved_entity_name = UNSET
        else:
            resolved_entity_name = self.resolved_entity_name

        value = self.value

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "label": label,
                "name": name,
                "readonly": readonly,
                "schema_fragment": schema_fragment,
            }
        )
        if resolved_entity_name is not UNSET:
            field_dict["resolved_entity_name"] = resolved_entity_name
        if value is not UNSET:
            field_dict["value"] = value

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.editable_parameter_field_schema_fragment import EditableParameterFieldSchemaFragment  # noqa: PLC0415

        d = dict(src_dict)
        label = d.pop("label")

        name = d.pop("name")

        readonly = d.pop("readonly")

        schema_fragment = EditableParameterFieldSchemaFragment.from_dict(d.pop("schema_fragment"))

        def _parse_resolved_entity_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        resolved_entity_name = _parse_resolved_entity_name(d.pop("resolved_entity_name", UNSET))

        value = d.pop("value", UNSET)

        editable_parameter_field = cls(
            label=label,
            name=name,
            readonly=readonly,
            schema_fragment=schema_fragment,
            resolved_entity_name=resolved_entity_name,
            value=value,
        )

        editable_parameter_field.additional_properties = d
        return editable_parameter_field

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
