from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.resolution_composite_key_component import ResolutionCompositeKeyComponent
    from ..models.resolution_composite_key_source_type_0 import ResolutionCompositeKeySourceType0


T = TypeVar("T", bound="ResolutionCompositeKey")


@_attrs_define
class ResolutionCompositeKey:
    """An entity-unique key: entities with equal values on every component merge.

    Attributes:
        components (list[ResolutionCompositeKeyComponent] | None | Unset): 1 to 8 components. A source_asset key needs
            at least one besides source_asset_id.
        name (None | str | Unset): Unique within the contract. Default composite_key_<n>.
        role (None | str | Unset): entity_unique (the only role).
        scope (None | str | Unset): project: matches entities across every source, for a business key all sources share.
            source_asset: matches only within one source table (Lodge adds a source_asset_id component), for row IDs that
            repeat between tables. Omitted: project, unless a component is source_asset_id, source_materialization_id or
            source_locator. Every run reports each key's reach and warns when per-source keys cannot cross the sources
            present.
        source (None | ResolutionCompositeKeySourceType0 | Unset): Set by Lodge on keys compiled from a tabular mapping
            (kind tabular_mapping); those keys are recompiled on every materialization. Omit it on keys you declare:
            declared keys survive materialization resyncs.
    """

    components: list[ResolutionCompositeKeyComponent] | None | Unset = UNSET
    name: None | str | Unset = UNSET
    role: None | str | Unset = UNSET
    scope: None | str | Unset = UNSET
    source: None | ResolutionCompositeKeySourceType0 | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.resolution_composite_key_source_type_0 import ResolutionCompositeKeySourceType0  # noqa: PLC0415

        components: list[dict[str, Any]] | None | Unset
        if isinstance(self.components, Unset):
            components = UNSET
        elif isinstance(self.components, list):
            components = []
            for components_type_0_item_data in self.components:
                components_type_0_item = components_type_0_item_data.to_dict()
                components.append(components_type_0_item)

        else:
            components = self.components

        name: None | str | Unset
        if isinstance(self.name, Unset):
            name = UNSET
        else:
            name = self.name

        role: None | str | Unset
        if isinstance(self.role, Unset):
            role = UNSET
        else:
            role = self.role

        scope: None | str | Unset
        if isinstance(self.scope, Unset):
            scope = UNSET
        else:
            scope = self.scope

        source: dict[str, Any] | None | Unset
        if isinstance(self.source, Unset):
            source = UNSET
        elif isinstance(self.source, ResolutionCompositeKeySourceType0):
            source = self.source.to_dict()
        else:
            source = self.source

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if components is not UNSET:
            field_dict["components"] = components
        if name is not UNSET:
            field_dict["name"] = name
        if role is not UNSET:
            field_dict["role"] = role
        if scope is not UNSET:
            field_dict["scope"] = scope
        if source is not UNSET:
            field_dict["source"] = source

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.resolution_composite_key_component import ResolutionCompositeKeyComponent  # noqa: PLC0415
        from ..models.resolution_composite_key_source_type_0 import ResolutionCompositeKeySourceType0  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_components(data: object) -> list[ResolutionCompositeKeyComponent] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                components_type_0 = []
                _components_type_0 = data
                for components_type_0_item_data in _components_type_0:
                    components_type_0_item = ResolutionCompositeKeyComponent.from_dict(components_type_0_item_data)

                    components_type_0.append(components_type_0_item)

                return components_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[ResolutionCompositeKeyComponent] | None | Unset, data)

        components = _parse_components(d.pop("components", UNSET))

        def _parse_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        name = _parse_name(d.pop("name", UNSET))

        def _parse_role(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        role = _parse_role(d.pop("role", UNSET))

        def _parse_scope(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        scope = _parse_scope(d.pop("scope", UNSET))

        def _parse_source(data: object) -> None | ResolutionCompositeKeySourceType0 | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                source_type_0 = ResolutionCompositeKeySourceType0.from_dict(data)

                return source_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | ResolutionCompositeKeySourceType0 | Unset, data)

        source = _parse_source(d.pop("source", UNSET))

        resolution_composite_key = cls(
            components=components,
            name=name,
            role=role,
            scope=scope,
            source=source,
        )

        resolution_composite_key.additional_properties = d
        return resolution_composite_key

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
