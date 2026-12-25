from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="IdentifierResolveRequest")


@_attrs_define
class IdentifierResolveRequest:
    """
    Attributes:
        namespace (str): Identifier namespace, as recorded on the entity's identifier claims (for example
            `court_metrics_team_id`). Known aliases are accepted.
        values (list[str]): Up to 1,000 identifier values. Each is normalized the way claims are stored (trimmed, case-
            folded where the namespace is case-insensitive).
        entity_type (None | str | Unset): Only report entities of this type. Omit to match any type.
    """

    namespace: str
    values: list[str]
    entity_type: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        namespace = self.namespace

        values = self.values

        entity_type: None | str | Unset
        if isinstance(self.entity_type, Unset):
            entity_type = UNSET
        else:
            entity_type = self.entity_type

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "namespace": namespace,
                "values": values,
            }
        )
        if entity_type is not UNSET:
            field_dict["entity_type"] = entity_type

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        namespace = d.pop("namespace")

        values = cast(list[str], d.pop("values"))

        def _parse_entity_type(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        entity_type = _parse_entity_type(d.pop("entity_type", UNSET))

        identifier_resolve_request = cls(
            namespace=namespace,
            values=values,
            entity_type=entity_type,
        )

        identifier_resolve_request.additional_properties = d
        return identifier_resolve_request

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
