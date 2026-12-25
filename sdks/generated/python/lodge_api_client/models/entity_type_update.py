from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.entity_type_update_clear_fields_item import EntityTypeUpdateClearFieldsItem
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.entity_type_update_geo_binding_type_0 import EntityTypeUpdateGeoBindingType0
    from ..models.entity_type_update_geo_track_binding_type_0 import EntityTypeUpdateGeoTrackBindingType0
    from ..models.entity_type_update_operational_config_type_0 import EntityTypeUpdateOperationalConfigType0
    from ..models.entity_type_update_properties_type_0_item import EntityTypeUpdatePropertiesType0Item
    from ..models.entity_type_update_summary_card_type_0 import EntityTypeUpdateSummaryCardType0
    from ..models.entity_type_update_time_binding_type_0 import EntityTypeUpdateTimeBindingType0


T = TypeVar("T", bound="EntityTypeUpdate")


@_attrs_define
class EntityTypeUpdate:
    """Partial update — ``None`` means "don't touch". Cannot
    rotate ``name`` or ``tenant_id`` (scope-immutable; rotation
    requires DELETE + create).

        Attributes:
            avatar_property (None | str | Unset): A url or string property on this type holding an image URL. Each entity
                without an uploaded picture shows that image as its avatar: Lodge fetches it once through its egress guard and
                serves it from Lodge, so apps read it with getEntityAvatar(entityId) and map cards show it with image: true.
            clear_fields (list[EntityTypeUpdateClearFieldsItem] | Unset): Nullable metadata fields to explicitly clear;
                omitted nulls still leave values unchanged. Clearing ``geo_binding`` unbinds the type and removes its entities
                from the map in the same transaction. Clearing ``geo_track_binding`` makes the type static: its tracks stop
                being readable, and nothing is deleted, because the observations live in the source DataTable. Clearing
                ``time_binding`` makes the type timeless again: every entity's valid window is cleared in the same transaction.
            color (None | str | Unset):
            defer_geo_placement (bool | Unset): Save the binding without placing this type's entities in the same request.
                Needed only for a type with more entities than can be placed inline, which is otherwise refused with 413.
                Setting it commits to finishing the pass via POST /admin/entity-types/{type_id}/place-geometry, which places in
                resumable slices; until that completes the type is bound with entities not yet on the map, which the placement
                report shows as entities above zero with nothing placed. Default: False.
            description (None | str | Unset):
            display_name (None | str | Unset):
            geo_binding (EntityTypeUpdateGeoBindingType0 | None | Unset): Declares how entities of this type get a position
                on the map. ``{}`` means unbound. Otherwise ``kind`` is one of ['geojson', 'lat_lon', 'wkt']: ``lat_lon`` names
                ``lat_property`` and ``lon_property``; ``wkt`` and ``geojson`` name a ``geometry_property`` that must be
                declared with type 'geometry'. An optional ``srid`` must be 4326, because nothing is reprojected and assuming
                another reference would place entities hundreds of kilometres off. A ``lat_lon`` binding may set ``temporal:
                true``: positions are then dated latitude/longitude observations (entity writes refuse flat coordinates and take
                dated values), and the type keeps a location history as a ``geo_track_binding`` over the same two properties
                would. A ``wkt`` or ``geojson`` binding may also style its shapes: ``height_property`` (a number property
                holding the shape's top above the ground) with ``height_unit`` 'm' or 'ft', and optionally
                ``base_height_property`` (a number property holding its bottom, same unit), raises polygons as 3D massing on the
                terrain; ``color_property`` with ``color_scale`` 'categorical' (string, enum, boolean or number property) or
                'numeric' (number property) colours them by that value. A shape with no positive height above its base draws
                flat. Changing ``kind`` or a placement property re-places this type's entities in the same transaction; changing
                only the style re-places nothing.
            geo_track_binding (EntityTypeUpdateGeoTrackBindingType0 | None | Unset): Declares how entities of this type
                move. ``{}`` means the type does not move. Otherwise ``kind`` is 'lat_lon_series' naming ``lat_property`` and
                ``lon_property``, which must be time-series properties whose backing DataTable holds the observations. The
                OPTIONAL ``path_property`` names a property declared with type 'geometry' whose cells hold the road polyline the
                SOURCE supplied for that leg; when present the map draws that real geometry and labels it 'supplied', and when
                absent it connects the observations and labels the result 'observed'. Nothing is ever interpolated into road
                shape by Lodge. An optional ``srid`` must be 4326. Changing this binding re-places nothing: motion is read from
                the source table at query time.
            icon (None | str | Unset):
            operational_config (EntityTypeUpdateOperationalConfigType0 | None | Unset):
            parent_type (None | str | Unset): DAG parent (subtype_of) type name in the same project. ``None`` leaves it
                unchanged.
            properties (list[EntityTypeUpdatePropertiesType0Item] | None | Unset): List of property dicts. Each must carry
                'name', 'type' in ['boolean', 'date', 'enum', 'geometry', 'json', 'number', 'string', 'url'], and (optional)
                'required', 'description', 'enum_values' (required iff type == 'enum') and 'temporal'. 'temporal': true marks a
                time-varying property (a location, an occupation, a status): entity writes then refuse a flat value for it and
                take dated values {value, valid_from, valid_to?}, stored as time-series observations. A property of type
                'geometry' or 'json' cannot be temporal. A 'json' property holds a structured value (an object such as a route
                plan, an array, or a scalar) stored as given; declare structured values 'json', since a 'string' property
                refuses an object. Every property you add must state 'temporal' true or false explicitly, or the write is
                refused: ask whether the value can differ for the same record on two different dates. Entity writes refuse a
                property the type does not declare. 'integer': true on a 'number' property requires whole numbers. Entity writes
                check every declared property's value against its type: unambiguous values are normalized (a numeric string to a
                number, 'true'/'false' to a boolean, a date to ISO 8601, a geometry to WKT) and anything else is refused with
                422.
            stratum (None | str | Unset): Schema layer for this type, one of ['operational', 'world']. ``None`` leaves it
                unchanged.
            summary_card (EntityTypeUpdateSummaryCardType0 | None | Unset): What the node summary card shows for entities of
                this type: title_property, fields (ordered property names; omit for the curated facts, [] shows no properties),
                image (true for attached media or {'property': name}), stats, links ([{label, href?, action?}]). ``{}`` and
                clearing both mean the built-in curated card.
            time_binding (EntityTypeUpdateTimeBindingType0 | None | Unset): When entities of this type are valid. {} means
                timeless. Otherwise {'valid_from_property': str, 'valid_to_property': str}, either key optional, each naming one
                of the type's own 'date' or 'string' properties holding ISO 8601 values. The window is derived onto every entity
                at property sync and drives the map replay clock and as-of reads.
            type_aliases (list[str] | None | Unset):
    """

    avatar_property: None | str | Unset = UNSET
    clear_fields: list[EntityTypeUpdateClearFieldsItem] | Unset = UNSET
    color: None | str | Unset = UNSET
    defer_geo_placement: bool | Unset = False
    description: None | str | Unset = UNSET
    display_name: None | str | Unset = UNSET
    geo_binding: EntityTypeUpdateGeoBindingType0 | None | Unset = UNSET
    geo_track_binding: EntityTypeUpdateGeoTrackBindingType0 | None | Unset = UNSET
    icon: None | str | Unset = UNSET
    operational_config: EntityTypeUpdateOperationalConfigType0 | None | Unset = UNSET
    parent_type: None | str | Unset = UNSET
    properties: list[EntityTypeUpdatePropertiesType0Item] | None | Unset = UNSET
    stratum: None | str | Unset = UNSET
    summary_card: EntityTypeUpdateSummaryCardType0 | None | Unset = UNSET
    time_binding: EntityTypeUpdateTimeBindingType0 | None | Unset = UNSET
    type_aliases: list[str] | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.entity_type_update_geo_binding_type_0 import EntityTypeUpdateGeoBindingType0  # noqa: PLC0415
        from ..models.entity_type_update_geo_track_binding_type_0 import EntityTypeUpdateGeoTrackBindingType0  # noqa: PLC0415
        from ..models.entity_type_update_operational_config_type_0 import EntityTypeUpdateOperationalConfigType0  # noqa: PLC0415
        from ..models.entity_type_update_summary_card_type_0 import EntityTypeUpdateSummaryCardType0  # noqa: PLC0415
        from ..models.entity_type_update_time_binding_type_0 import EntityTypeUpdateTimeBindingType0  # noqa: PLC0415

        avatar_property: None | str | Unset
        if isinstance(self.avatar_property, Unset):
            avatar_property = UNSET
        else:
            avatar_property = self.avatar_property

        clear_fields: list[str] | Unset = UNSET
        if not isinstance(self.clear_fields, Unset):
            clear_fields = []
            for clear_fields_item_data in self.clear_fields:
                clear_fields_item = clear_fields_item_data.value
                clear_fields.append(clear_fields_item)

        color: None | str | Unset
        if isinstance(self.color, Unset):
            color = UNSET
        else:
            color = self.color

        defer_geo_placement = self.defer_geo_placement

        description: None | str | Unset
        if isinstance(self.description, Unset):
            description = UNSET
        else:
            description = self.description

        display_name: None | str | Unset
        if isinstance(self.display_name, Unset):
            display_name = UNSET
        else:
            display_name = self.display_name

        geo_binding: dict[str, Any] | None | Unset
        if isinstance(self.geo_binding, Unset):
            geo_binding = UNSET
        elif isinstance(self.geo_binding, EntityTypeUpdateGeoBindingType0):
            geo_binding = self.geo_binding.to_dict()
        else:
            geo_binding = self.geo_binding

        geo_track_binding: dict[str, Any] | None | Unset
        if isinstance(self.geo_track_binding, Unset):
            geo_track_binding = UNSET
        elif isinstance(self.geo_track_binding, EntityTypeUpdateGeoTrackBindingType0):
            geo_track_binding = self.geo_track_binding.to_dict()
        else:
            geo_track_binding = self.geo_track_binding

        icon: None | str | Unset
        if isinstance(self.icon, Unset):
            icon = UNSET
        else:
            icon = self.icon

        operational_config: dict[str, Any] | None | Unset
        if isinstance(self.operational_config, Unset):
            operational_config = UNSET
        elif isinstance(self.operational_config, EntityTypeUpdateOperationalConfigType0):
            operational_config = self.operational_config.to_dict()
        else:
            operational_config = self.operational_config

        parent_type: None | str | Unset
        if isinstance(self.parent_type, Unset):
            parent_type = UNSET
        else:
            parent_type = self.parent_type

        properties: list[dict[str, Any]] | None | Unset
        if isinstance(self.properties, Unset):
            properties = UNSET
        elif isinstance(self.properties, list):
            properties = []
            for properties_type_0_item_data in self.properties:
                properties_type_0_item = properties_type_0_item_data.to_dict()
                properties.append(properties_type_0_item)

        else:
            properties = self.properties

        stratum: None | str | Unset
        if isinstance(self.stratum, Unset):
            stratum = UNSET
        else:
            stratum = self.stratum

        summary_card: dict[str, Any] | None | Unset
        if isinstance(self.summary_card, Unset):
            summary_card = UNSET
        elif isinstance(self.summary_card, EntityTypeUpdateSummaryCardType0):
            summary_card = self.summary_card.to_dict()
        else:
            summary_card = self.summary_card

        time_binding: dict[str, Any] | None | Unset
        if isinstance(self.time_binding, Unset):
            time_binding = UNSET
        elif isinstance(self.time_binding, EntityTypeUpdateTimeBindingType0):
            time_binding = self.time_binding.to_dict()
        else:
            time_binding = self.time_binding

        type_aliases: list[str] | None | Unset
        if isinstance(self.type_aliases, Unset):
            type_aliases = UNSET
        elif isinstance(self.type_aliases, list):
            type_aliases = self.type_aliases

        else:
            type_aliases = self.type_aliases

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if avatar_property is not UNSET:
            field_dict["avatar_property"] = avatar_property
        if clear_fields is not UNSET:
            field_dict["clear_fields"] = clear_fields
        if color is not UNSET:
            field_dict["color"] = color
        if defer_geo_placement is not UNSET:
            field_dict["defer_geo_placement"] = defer_geo_placement
        if description is not UNSET:
            field_dict["description"] = description
        if display_name is not UNSET:
            field_dict["display_name"] = display_name
        if geo_binding is not UNSET:
            field_dict["geo_binding"] = geo_binding
        if geo_track_binding is not UNSET:
            field_dict["geo_track_binding"] = geo_track_binding
        if icon is not UNSET:
            field_dict["icon"] = icon
        if operational_config is not UNSET:
            field_dict["operational_config"] = operational_config
        if parent_type is not UNSET:
            field_dict["parent_type"] = parent_type
        if properties is not UNSET:
            field_dict["properties"] = properties
        if stratum is not UNSET:
            field_dict["stratum"] = stratum
        if summary_card is not UNSET:
            field_dict["summary_card"] = summary_card
        if time_binding is not UNSET:
            field_dict["time_binding"] = time_binding
        if type_aliases is not UNSET:
            field_dict["type_aliases"] = type_aliases

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.entity_type_update_geo_binding_type_0 import EntityTypeUpdateGeoBindingType0  # noqa: PLC0415
        from ..models.entity_type_update_geo_track_binding_type_0 import EntityTypeUpdateGeoTrackBindingType0  # noqa: PLC0415
        from ..models.entity_type_update_operational_config_type_0 import EntityTypeUpdateOperationalConfigType0  # noqa: PLC0415
        from ..models.entity_type_update_properties_type_0_item import EntityTypeUpdatePropertiesType0Item  # noqa: PLC0415
        from ..models.entity_type_update_summary_card_type_0 import EntityTypeUpdateSummaryCardType0  # noqa: PLC0415
        from ..models.entity_type_update_time_binding_type_0 import EntityTypeUpdateTimeBindingType0  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_avatar_property(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        avatar_property = _parse_avatar_property(d.pop("avatar_property", UNSET))

        _clear_fields = d.pop("clear_fields", UNSET)
        clear_fields: list[EntityTypeUpdateClearFieldsItem] | Unset = UNSET
        if _clear_fields is not UNSET:
            clear_fields = []
            for clear_fields_item_data in _clear_fields:
                clear_fields_item = EntityTypeUpdateClearFieldsItem(clear_fields_item_data)

                clear_fields.append(clear_fields_item)

        def _parse_color(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        color = _parse_color(d.pop("color", UNSET))

        defer_geo_placement = d.pop("defer_geo_placement", UNSET)

        def _parse_description(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        description = _parse_description(d.pop("description", UNSET))

        def _parse_display_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        display_name = _parse_display_name(d.pop("display_name", UNSET))

        def _parse_geo_binding(data: object) -> EntityTypeUpdateGeoBindingType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                geo_binding_type_0 = EntityTypeUpdateGeoBindingType0.from_dict(data)

                return geo_binding_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(EntityTypeUpdateGeoBindingType0 | None | Unset, data)

        geo_binding = _parse_geo_binding(d.pop("geo_binding", UNSET))

        def _parse_geo_track_binding(data: object) -> EntityTypeUpdateGeoTrackBindingType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                geo_track_binding_type_0 = EntityTypeUpdateGeoTrackBindingType0.from_dict(data)

                return geo_track_binding_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(EntityTypeUpdateGeoTrackBindingType0 | None | Unset, data)

        geo_track_binding = _parse_geo_track_binding(d.pop("geo_track_binding", UNSET))

        def _parse_icon(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        icon = _parse_icon(d.pop("icon", UNSET))

        def _parse_operational_config(data: object) -> EntityTypeUpdateOperationalConfigType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                operational_config_type_0 = EntityTypeUpdateOperationalConfigType0.from_dict(data)

                return operational_config_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(EntityTypeUpdateOperationalConfigType0 | None | Unset, data)

        operational_config = _parse_operational_config(d.pop("operational_config", UNSET))

        def _parse_parent_type(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        parent_type = _parse_parent_type(d.pop("parent_type", UNSET))

        def _parse_properties(data: object) -> list[EntityTypeUpdatePropertiesType0Item] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                properties_type_0 = []
                _properties_type_0 = data
                for properties_type_0_item_data in _properties_type_0:
                    properties_type_0_item = EntityTypeUpdatePropertiesType0Item.from_dict(properties_type_0_item_data)

                    properties_type_0.append(properties_type_0_item)

                return properties_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[EntityTypeUpdatePropertiesType0Item] | None | Unset, data)

        properties = _parse_properties(d.pop("properties", UNSET))

        def _parse_stratum(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        stratum = _parse_stratum(d.pop("stratum", UNSET))

        def _parse_summary_card(data: object) -> EntityTypeUpdateSummaryCardType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                summary_card_type_0 = EntityTypeUpdateSummaryCardType0.from_dict(data)

                return summary_card_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(EntityTypeUpdateSummaryCardType0 | None | Unset, data)

        summary_card = _parse_summary_card(d.pop("summary_card", UNSET))

        def _parse_time_binding(data: object) -> EntityTypeUpdateTimeBindingType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                time_binding_type_0 = EntityTypeUpdateTimeBindingType0.from_dict(data)

                return time_binding_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(EntityTypeUpdateTimeBindingType0 | None | Unset, data)

        time_binding = _parse_time_binding(d.pop("time_binding", UNSET))

        def _parse_type_aliases(data: object) -> list[str] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                type_aliases_type_0 = cast(list[str], data)

                return type_aliases_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[str] | None | Unset, data)

        type_aliases = _parse_type_aliases(d.pop("type_aliases", UNSET))

        entity_type_update = cls(
            avatar_property=avatar_property,
            clear_fields=clear_fields,
            color=color,
            defer_geo_placement=defer_geo_placement,
            description=description,
            display_name=display_name,
            geo_binding=geo_binding,
            geo_track_binding=geo_track_binding,
            icon=icon,
            operational_config=operational_config,
            parent_type=parent_type,
            properties=properties,
            stratum=stratum,
            summary_card=summary_card,
            time_binding=time_binding,
            type_aliases=type_aliases,
        )

        entity_type_update.additional_properties = d
        return entity_type_update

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
