from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.resolved_type_read_extras import ResolvedTypeReadExtras
    from ..models.resolved_type_read_properties_item import ResolvedTypeReadPropertiesItem


T = TypeVar("T", bound="ResolvedTypeRead")


@_attrs_define
class ResolvedTypeRead:
    """
    Attributes:
        deprecated (bool):
        display_name (str):
        extras (ResolvedTypeReadExtras):
        library_id (None | UUID):
        name (str):
        properties (list[ResolvedTypeReadPropertiesItem]):
        source (str):
        color (None | str | Unset):
        icon (None | str | Unset):
    """

    deprecated: bool
    display_name: str
    extras: ResolvedTypeReadExtras
    library_id: None | UUID
    name: str
    properties: list[ResolvedTypeReadPropertiesItem]
    source: str
    color: None | str | Unset = UNSET
    icon: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        deprecated = self.deprecated

        display_name = self.display_name

        extras = self.extras.to_dict()

        library_id: None | str
        if isinstance(self.library_id, UUID):
            library_id = str(self.library_id)
        else:
            library_id = self.library_id

        name = self.name

        properties = []
        for properties_item_data in self.properties:
            properties_item = properties_item_data.to_dict()
            properties.append(properties_item)

        source = self.source

        color: None | str | Unset
        if isinstance(self.color, Unset):
            color = UNSET
        else:
            color = self.color

        icon: None | str | Unset
        if isinstance(self.icon, Unset):
            icon = UNSET
        else:
            icon = self.icon

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "deprecated": deprecated,
                "display_name": display_name,
                "extras": extras,
                "library_id": library_id,
                "name": name,
                "properties": properties,
                "source": source,
            }
        )
        if color is not UNSET:
            field_dict["color"] = color
        if icon is not UNSET:
            field_dict["icon"] = icon

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.resolved_type_read_extras import ResolvedTypeReadExtras  # noqa: PLC0415
        from ..models.resolved_type_read_properties_item import ResolvedTypeReadPropertiesItem  # noqa: PLC0415

        d = dict(src_dict)
        deprecated = d.pop("deprecated")

        display_name = d.pop("display_name")

        extras = ResolvedTypeReadExtras.from_dict(d.pop("extras"))

        def _parse_library_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                library_id_type_0 = UUID(data)

                return library_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        library_id = _parse_library_id(d.pop("library_id"))

        name = d.pop("name")

        properties = []
        _properties = d.pop("properties")
        for properties_item_data in _properties:
            properties_item = ResolvedTypeReadPropertiesItem.from_dict(properties_item_data)

            properties.append(properties_item)

        source = d.pop("source")

        def _parse_color(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        color = _parse_color(d.pop("color", UNSET))

        def _parse_icon(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        icon = _parse_icon(d.pop("icon", UNSET))

        resolved_type_read = cls(
            deprecated=deprecated,
            display_name=display_name,
            extras=extras,
            library_id=library_id,
            name=name,
            properties=properties,
            source=source,
            color=color,
            icon=icon,
        )

        resolved_type_read.additional_properties = d
        return resolved_type_read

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
