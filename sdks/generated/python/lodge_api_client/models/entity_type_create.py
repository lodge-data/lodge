from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.entity_type_create_geo_binding import EntityTypeCreateGeoBinding
    from ..models.entity_type_create_geo_track_binding import EntityTypeCreateGeoTrackBinding
    from ..models.entity_type_create_operational_config import EntityTypeCreateOperationalConfig
    from ..models.entity_type_create_properties_item import EntityTypeCreatePropertiesItem
    from ..models.entity_type_create_time_binding import EntityTypeCreateTimeBinding


T = TypeVar("T", bound="EntityTypeCreate")


@_attrs_define
class EntityTypeCreate:
    """
    Attributes:
        display_name (str):
        name (str): Stable identifier — lowercase letters, digits, underscores; first char a letter (e.g. 'person',
            'research_grant').
        project_id (UUID): Project that owns this ontology type.
        color (None | str | Unset): Hex color including the leading '#' (e.g. '#3b82f6').
        defer_geo_placement (bool | Unset): Save the binding without placing this type's entities in the same request.
            Needed only for a type with more entities than can be placed inline, which is otherwise refused with 413.
            Setting it commits to finishing the pass via POST /admin/entity-types/{type_id}/place-geometry, which places in
            resumable slices; until that completes the type is bound with entities not yet on the map, which the placement
            report shows as entities above zero with nothing placed. Default: False.
        description (None | str | Unset):
        geo_binding (EntityTypeCreateGeoBinding | Unset): Declares how entities of this type get a position on the map.
            ``{}`` means unbound. Otherwise ``kind`` is one of ['geojson', 'lat_lon', 'wkt']: ``lat_lon`` names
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
        geo_track_binding (EntityTypeCreateGeoTrackBinding | Unset): Declares how entities of this type move. ``{}``
            means the type does not move. Otherwise ``kind`` is 'lat_lon_series' naming ``lat_property`` and
            ``lon_property``, which must be time-series properties whose backing DataTable holds the observations. The
            OPTIONAL ``path_property`` names a property declared with type 'geometry' whose cells hold the road polyline the
            SOURCE supplied for that leg; when present the map draws that real geometry and labels it 'supplied', and when
            absent it connects the observations and labels the result 'observed'. Nothing is ever interpolated into road
            shape by Lodge. An optional ``srid`` must be 4326. Changing this binding re-places nothing: motion is read from
            the source table at query time.
        icon (None | str | Unset):
        operational_config (EntityTypeCreateOperationalConfig | Unset): Operational state model for this ontology type.
            Expected shape: {enabled: bool, states: [{name, display_name?, description?, color?, icon?, terminal?}],
            initial_state?: string}.
        parent_type (None | str | Unset): Name of another entity type in the same project that is this type's DAG parent
            (subtype_of). Must share this type's stratum and not create a cycle.
        properties (list[EntityTypeCreatePropertiesItem] | Unset): List of property dicts. Each must carry 'name',
            'type' in ['boolean', 'date', 'enum', 'geometry', 'json', 'number', 'string', 'url'], and (optional) 'required',
            'description', 'enum_values' (required iff type == 'enum') and 'temporal'. 'temporal': true marks a time-varying
            property (a location, an occupation, a status): entity writes then refuse a flat value for it and take dated
            values {value, valid_from, valid_to?}, stored as time-series observations. A property of type 'geometry' or
            'json' cannot be temporal. A 'json' property holds a structured value (an object such as a route plan, an array,
            or a scalar) stored as given; declare structured values 'json', since a 'string' property refuses an object.
            Every property you add must state 'temporal' true or false explicitly, or the write is refused: ask whether the
            value can differ for the same record on two different dates. Entity writes refuse a property the type does not
            declare. 'integer': true on a 'number' property requires whole numbers. Entity writes check every declared
            property's value against its type: unambiguous values are normalized (a numeric string to a number,
            'true'/'false' to a boolean, a date to ISO 8601, a geometry to WKT) and anything else is refused with 422.
        stratum (str | Unset): Schema layer for this type, one of ['operational', 'world']: 'world' for resolved real-
            world entities, or 'operational' for process objects that are never resolved. Default: 'world'.
        time_binding (EntityTypeCreateTimeBinding | Unset): When entities of this type are valid. {} means timeless.
            Otherwise {'valid_from_property': str, 'valid_to_property': str}, either key optional, each naming one of the
            type's own 'date' or 'string' properties holding ISO 8601 values. The window is derived onto every entity at
            property sync and drives the map replay clock and as-of reads.
        type_aliases (list[str] | Unset): Raw extracted types that canonicalize to this definition's name at ingest,
            e.g. ['team', 'football_team'] on 'sports_team'. Mirrors predicate aliases.
    """

    display_name: str
    name: str
    project_id: UUID
    color: None | str | Unset = UNSET
    defer_geo_placement: bool | Unset = False
    description: None | str | Unset = UNSET
    geo_binding: EntityTypeCreateGeoBinding | Unset = UNSET
    geo_track_binding: EntityTypeCreateGeoTrackBinding | Unset = UNSET
    icon: None | str | Unset = UNSET
    operational_config: EntityTypeCreateOperationalConfig | Unset = UNSET
    parent_type: None | str | Unset = UNSET
    properties: list[EntityTypeCreatePropertiesItem] | Unset = UNSET
    stratum: str | Unset = "world"
    time_binding: EntityTypeCreateTimeBinding | Unset = UNSET
    type_aliases: list[str] | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        display_name = self.display_name

        name = self.name

        project_id = str(self.project_id)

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

        geo_binding: dict[str, Any] | Unset = UNSET
        if not isinstance(self.geo_binding, Unset):
            geo_binding = self.geo_binding.to_dict()

        geo_track_binding: dict[str, Any] | Unset = UNSET
        if not isinstance(self.geo_track_binding, Unset):
            geo_track_binding = self.geo_track_binding.to_dict()

        icon: None | str | Unset
        if isinstance(self.icon, Unset):
            icon = UNSET
        else:
            icon = self.icon

        operational_config: dict[str, Any] | Unset = UNSET
        if not isinstance(self.operational_config, Unset):
            operational_config = self.operational_config.to_dict()

        parent_type: None | str | Unset
        if isinstance(self.parent_type, Unset):
            parent_type = UNSET
        else:
            parent_type = self.parent_type

        properties: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.properties, Unset):
            properties = []
            for properties_item_data in self.properties:
                properties_item = properties_item_data.to_dict()
                properties.append(properties_item)

        stratum = self.stratum

        time_binding: dict[str, Any] | Unset = UNSET
        if not isinstance(self.time_binding, Unset):
            time_binding = self.time_binding.to_dict()

        type_aliases: list[str] | Unset = UNSET
        if not isinstance(self.type_aliases, Unset):
            type_aliases = self.type_aliases

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "display_name": display_name,
                "name": name,
                "project_id": project_id,
            }
        )
        if color is not UNSET:
            field_dict["color"] = color
        if defer_geo_placement is not UNSET:
            field_dict["defer_geo_placement"] = defer_geo_placement
        if description is not UNSET:
            field_dict["description"] = description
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
        if time_binding is not UNSET:
            field_dict["time_binding"] = time_binding
        if type_aliases is not UNSET:
            field_dict["type_aliases"] = type_aliases

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.entity_type_create_geo_binding import EntityTypeCreateGeoBinding  # noqa: PLC0415
        from ..models.entity_type_create_geo_track_binding import EntityTypeCreateGeoTrackBinding  # noqa: PLC0415
        from ..models.entity_type_create_operational_config import EntityTypeCreateOperationalConfig  # noqa: PLC0415
        from ..models.entity_type_create_properties_item import EntityTypeCreatePropertiesItem  # noqa: PLC0415
        from ..models.entity_type_create_time_binding import EntityTypeCreateTimeBinding  # noqa: PLC0415

        d = dict(src_dict)
        display_name = d.pop("display_name")

        name = d.pop("name")

        project_id = UUID(d.pop("project_id"))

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

        _geo_binding = d.pop("geo_binding", UNSET)
        geo_binding: EntityTypeCreateGeoBinding | Unset
        if isinstance(_geo_binding, Unset):
            geo_binding = UNSET
        else:
            geo_binding = EntityTypeCreateGeoBinding.from_dict(_geo_binding)

        _geo_track_binding = d.pop("geo_track_binding", UNSET)
        geo_track_binding: EntityTypeCreateGeoTrackBinding | Unset
        if isinstance(_geo_track_binding, Unset):
            geo_track_binding = UNSET
        else:
            geo_track_binding = EntityTypeCreateGeoTrackBinding.from_dict(_geo_track_binding)

        def _parse_icon(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        icon = _parse_icon(d.pop("icon", UNSET))

        _operational_config = d.pop("operational_config", UNSET)
        operational_config: EntityTypeCreateOperationalConfig | Unset
        if isinstance(_operational_config, Unset):
            operational_config = UNSET
        else:
            operational_config = EntityTypeCreateOperationalConfig.from_dict(_operational_config)

        def _parse_parent_type(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        parent_type = _parse_parent_type(d.pop("parent_type", UNSET))

        _properties = d.pop("properties", UNSET)
        properties: list[EntityTypeCreatePropertiesItem] | Unset = UNSET
        if _properties is not UNSET:
            properties = []
            for properties_item_data in _properties:
                properties_item = EntityTypeCreatePropertiesItem.from_dict(properties_item_data)

                properties.append(properties_item)

        stratum = d.pop("stratum", UNSET)

        _time_binding = d.pop("time_binding", UNSET)
        time_binding: EntityTypeCreateTimeBinding | Unset
        if isinstance(_time_binding, Unset):
            time_binding = UNSET
        else:
            time_binding = EntityTypeCreateTimeBinding.from_dict(_time_binding)

        type_aliases = cast(list[str], d.pop("type_aliases", UNSET))

        entity_type_create = cls(
            display_name=display_name,
            name=name,
            project_id=project_id,
            color=color,
            defer_geo_placement=defer_geo_placement,
            description=description,
            geo_binding=geo_binding,
            geo_track_binding=geo_track_binding,
            icon=icon,
            operational_config=operational_config,
            parent_type=parent_type,
            properties=properties,
            stratum=stratum,
            time_binding=time_binding,
            type_aliases=type_aliases,
        )

        entity_type_create.additional_properties = d
        return entity_type_create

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
