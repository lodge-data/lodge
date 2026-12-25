from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.resolution_composite_key import ResolutionCompositeKey


T = TypeVar("T", bound="ResolutionCompositeKeyConfig")


@_attrs_define
class ResolutionCompositeKeyConfig:
    """Composite identity keys for the entity type.

    Attributes:
        keys (list[ResolutionCompositeKey] | None | Unset): Example cross-source key: {"keys": [{"name":
            "email_and_name", "scope": "project", "components": [{"kind": "identifier", "namespace": "email"}, {"kind":
            "property", "path": "full_name"}]}]}. An update replaces the whole list, so send back the keys you keep.
    """

    keys: list[ResolutionCompositeKey] | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        keys: list[dict[str, Any]] | None | Unset
        if isinstance(self.keys, Unset):
            keys = UNSET
        elif isinstance(self.keys, list):
            keys = []
            for keys_type_0_item_data in self.keys:
                keys_type_0_item = keys_type_0_item_data.to_dict()
                keys.append(keys_type_0_item)

        else:
            keys = self.keys

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if keys is not UNSET:
            field_dict["keys"] = keys

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.resolution_composite_key import ResolutionCompositeKey  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_keys(data: object) -> list[ResolutionCompositeKey] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                keys_type_0 = []
                _keys_type_0 = data
                for keys_type_0_item_data in _keys_type_0:
                    keys_type_0_item = ResolutionCompositeKey.from_dict(keys_type_0_item_data)

                    keys_type_0.append(keys_type_0_item)

                return keys_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[ResolutionCompositeKey] | None | Unset, data)

        keys = _parse_keys(d.pop("keys", UNSET))

        resolution_composite_key_config = cls(
            keys=keys,
        )

        resolution_composite_key_config.additional_properties = d
        return resolution_composite_key_config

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
