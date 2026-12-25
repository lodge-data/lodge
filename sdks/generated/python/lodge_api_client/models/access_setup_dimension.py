from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.access_setup_dimension_kind import AccessSetupDimensionKind

if TYPE_CHECKING:
    from ..models.access_setup_key import AccessSetupKey


T = TypeVar("T", bound="AccessSetupDimension")


@_attrs_define
class AccessSetupDimension:
    """
    Attributes:
        case_sensitive (bool):
        id (UUID):
        key (str):
        keys (list[AccessSetupKey]):
        kind (AccessSetupDimensionKind):
        name (str):
    """

    case_sensitive: bool
    id: UUID
    key: str
    keys: list[AccessSetupKey]
    kind: AccessSetupDimensionKind
    name: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        case_sensitive = self.case_sensitive

        id = str(self.id)

        key = self.key

        keys = []
        for keys_item_data in self.keys:
            keys_item = keys_item_data.to_dict()
            keys.append(keys_item)

        kind = self.kind.value

        name = self.name

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "case_sensitive": case_sensitive,
                "id": id,
                "key": key,
                "keys": keys,
                "kind": kind,
                "name": name,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.access_setup_key import AccessSetupKey  # noqa: PLC0415

        d = dict(src_dict)
        case_sensitive = d.pop("case_sensitive")

        id = UUID(d.pop("id"))

        key = d.pop("key")

        keys = []
        _keys = d.pop("keys")
        for keys_item_data in _keys:
            keys_item = AccessSetupKey.from_dict(keys_item_data)

            keys.append(keys_item)

        kind = AccessSetupDimensionKind(d.pop("kind"))

        name = d.pop("name")

        access_setup_dimension = cls(
            case_sensitive=case_sensitive,
            id=id,
            key=key,
            keys=keys,
            kind=kind,
            name=name,
        )

        access_setup_dimension.additional_properties = d
        return access_setup_dimension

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
