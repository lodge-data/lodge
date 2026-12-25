from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.entity_property_facet import EntityPropertyFacet
    from ..models.entity_type_facet import EntityTypeFacet


T = TypeVar("T", bound="EntityFacets")


@_attrs_define
class EntityFacets:
    """
    Attributes:
        filter_format (str):
        filterable_properties (list[EntityPropertyFacet]):
        as_of (datetime.datetime | None | Unset):
        entity_types (list[EntityTypeFacet] | Unset): Empty when include_entity_types is false.
        partial (bool | None | Unset):
        source (None | str | Unset): "live", "cache", or "mixed".
        stale (bool | None | Unset):
    """

    filter_format: str
    filterable_properties: list[EntityPropertyFacet]
    as_of: datetime.datetime | None | Unset = UNSET
    entity_types: list[EntityTypeFacet] | Unset = UNSET
    partial: bool | None | Unset = UNSET
    source: None | str | Unset = UNSET
    stale: bool | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        filter_format = self.filter_format

        filterable_properties = []
        for filterable_properties_item_data in self.filterable_properties:
            filterable_properties_item = filterable_properties_item_data.to_dict()
            filterable_properties.append(filterable_properties_item)

        as_of: None | str | Unset
        if isinstance(self.as_of, Unset):
            as_of = UNSET
        elif isinstance(self.as_of, datetime.datetime):
            as_of = self.as_of.isoformat()
        else:
            as_of = self.as_of

        entity_types: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.entity_types, Unset):
            entity_types = []
            for entity_types_item_data in self.entity_types:
                entity_types_item = entity_types_item_data.to_dict()
                entity_types.append(entity_types_item)

        partial: bool | None | Unset
        if isinstance(self.partial, Unset):
            partial = UNSET
        else:
            partial = self.partial

        source: None | str | Unset
        if isinstance(self.source, Unset):
            source = UNSET
        else:
            source = self.source

        stale: bool | None | Unset
        if isinstance(self.stale, Unset):
            stale = UNSET
        else:
            stale = self.stale

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "filter_format": filter_format,
                "filterable_properties": filterable_properties,
            }
        )
        if as_of is not UNSET:
            field_dict["as_of"] = as_of
        if entity_types is not UNSET:
            field_dict["entity_types"] = entity_types
        if partial is not UNSET:
            field_dict["partial"] = partial
        if source is not UNSET:
            field_dict["source"] = source
        if stale is not UNSET:
            field_dict["stale"] = stale

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.entity_property_facet import EntityPropertyFacet  # noqa: PLC0415
        from ..models.entity_type_facet import EntityTypeFacet  # noqa: PLC0415

        d = dict(src_dict)
        filter_format = d.pop("filter_format")

        filterable_properties = []
        _filterable_properties = d.pop("filterable_properties")
        for filterable_properties_item_data in _filterable_properties:
            filterable_properties_item = EntityPropertyFacet.from_dict(filterable_properties_item_data)

            filterable_properties.append(filterable_properties_item)

        def _parse_as_of(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                as_of_type_0 = datetime.datetime.fromisoformat(data)

                return as_of_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        as_of = _parse_as_of(d.pop("as_of", UNSET))

        _entity_types = d.pop("entity_types", UNSET)
        entity_types: list[EntityTypeFacet] | Unset = UNSET
        if _entity_types is not UNSET:
            entity_types = []
            for entity_types_item_data in _entity_types:
                entity_types_item = EntityTypeFacet.from_dict(entity_types_item_data)

                entity_types.append(entity_types_item)

        def _parse_partial(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        partial = _parse_partial(d.pop("partial", UNSET))

        def _parse_source(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        source = _parse_source(d.pop("source", UNSET))

        def _parse_stale(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        stale = _parse_stale(d.pop("stale", UNSET))

        entity_facets = cls(
            filter_format=filter_format,
            filterable_properties=filterable_properties,
            as_of=as_of,
            entity_types=entity_types,
            partial=partial,
            source=source,
            stale=stale,
        )

        entity_facets.additional_properties = d
        return entity_facets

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
