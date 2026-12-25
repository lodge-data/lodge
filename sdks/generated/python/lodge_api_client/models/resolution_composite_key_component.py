from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="ResolutionCompositeKeyComponent")


@_attrs_define
class ResolutionCompositeKeyComponent:
    """One value a composite key is built from.

    Attributes:
        allow_blank (bool | None | Unset): property/source_locator only: a present but blank value matches other blanks
            instead of excluding the entity from the key.
        kind (None | str | Unset): identifier: the entity's identifier claim in namespace (normalized value). property:
            the entity property at path, trimmed with whitespace collapsed, compared exactly (case-sensitive).
            source_locator: the source row locator at path. source_asset_kind, source_asset_id, source_materialization_id:
            the entity's source fields; the last two differ per source, so a key holding one matches only within one source.
            related_entity: the one record this entity links to through relationship_type, so two entities linked to the
            same record match however their own values are spelled.
        namespace (None | str | Unset): Required for identifier: a registered namespace, e.g. email.
        path (Any | Unset): Required for property and source_locator: a dotted string such as "full_name" or a list of
            keys such as ["address", "postal_code"].
        relationship_type (None | str | Unset): Required for related_entity: the type of the relationship from this
            entity to the record it is compared by. An entity linked to no record, or to several different ones, is left out
            of the key.
    """

    allow_blank: bool | None | Unset = UNSET
    kind: None | str | Unset = UNSET
    namespace: None | str | Unset = UNSET
    path: Any | Unset = UNSET
    relationship_type: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        allow_blank: bool | None | Unset
        if isinstance(self.allow_blank, Unset):
            allow_blank = UNSET
        else:
            allow_blank = self.allow_blank

        kind: None | str | Unset
        if isinstance(self.kind, Unset):
            kind = UNSET
        else:
            kind = self.kind

        namespace: None | str | Unset
        if isinstance(self.namespace, Unset):
            namespace = UNSET
        else:
            namespace = self.namespace

        path = self.path

        relationship_type: None | str | Unset
        if isinstance(self.relationship_type, Unset):
            relationship_type = UNSET
        else:
            relationship_type = self.relationship_type

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if allow_blank is not UNSET:
            field_dict["allow_blank"] = allow_blank
        if kind is not UNSET:
            field_dict["kind"] = kind
        if namespace is not UNSET:
            field_dict["namespace"] = namespace
        if path is not UNSET:
            field_dict["path"] = path
        if relationship_type is not UNSET:
            field_dict["relationship_type"] = relationship_type

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)

        def _parse_allow_blank(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        allow_blank = _parse_allow_blank(d.pop("allow_blank", UNSET))

        def _parse_kind(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        kind = _parse_kind(d.pop("kind", UNSET))

        def _parse_namespace(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        namespace = _parse_namespace(d.pop("namespace", UNSET))

        path = d.pop("path", UNSET)

        def _parse_relationship_type(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        relationship_type = _parse_relationship_type(d.pop("relationship_type", UNSET))

        resolution_composite_key_component = cls(
            allow_blank=allow_blank,
            kind=kind,
            namespace=namespace,
            path=path,
            relationship_type=relationship_type,
        )

        resolution_composite_key_component.additional_properties = d
        return resolution_composite_key_component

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
