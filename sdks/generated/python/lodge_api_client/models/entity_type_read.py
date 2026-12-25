from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.entity_type_read_geo_binding import EntityTypeReadGeoBinding
    from ..models.entity_type_read_geo_track_binding import EntityTypeReadGeoTrackBinding
    from ..models.entity_type_read_operation_types_item import EntityTypeReadOperationTypesItem
    from ..models.entity_type_read_operational_config import EntityTypeReadOperationalConfig
    from ..models.entity_type_read_properties_item import EntityTypeReadPropertiesItem
    from ..models.entity_type_read_summary_card import EntityTypeReadSummaryCard
    from ..models.entity_type_read_time_binding import EntityTypeReadTimeBinding


T = TypeVar("T", bound="EntityTypeRead")


@_attrs_define
class EntityTypeRead:
    """
    Attributes:
        color (None | str):
        created_at (datetime.datetime):
        created_by (None | UUID):
        deprecated_at (datetime.datetime | None):
        description (None | str):
        display_name (str):
        geo_binding (EntityTypeReadGeoBinding):
        geo_track_binding (EntityTypeReadGeoTrackBinding):
        icon (None | str):
        id (UUID):
        name (str):
        operational_config (EntityTypeReadOperationalConfig):
        parent_type (None | str):
        project_id (None | UUID):
        properties (list[EntityTypeReadPropertiesItem]):
        stratum (str):
        summary_card (EntityTypeReadSummaryCard):
        tenant_id (None | UUID):
        type_aliases (list[str]):
        updated_at (datetime.datetime):
        avatar_property (None | str | Unset):
        operation_types (list[EntityTypeReadOperationTypesItem] | Unset):
        time_binding (EntityTypeReadTimeBinding | Unset):
    """

    color: None | str
    created_at: datetime.datetime
    created_by: None | UUID
    deprecated_at: datetime.datetime | None
    description: None | str
    display_name: str
    geo_binding: EntityTypeReadGeoBinding
    geo_track_binding: EntityTypeReadGeoTrackBinding
    icon: None | str
    id: UUID
    name: str
    operational_config: EntityTypeReadOperationalConfig
    parent_type: None | str
    project_id: None | UUID
    properties: list[EntityTypeReadPropertiesItem]
    stratum: str
    summary_card: EntityTypeReadSummaryCard
    tenant_id: None | UUID
    type_aliases: list[str]
    updated_at: datetime.datetime
    avatar_property: None | str | Unset = UNSET
    operation_types: list[EntityTypeReadOperationTypesItem] | Unset = UNSET
    time_binding: EntityTypeReadTimeBinding | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        color: None | str
        color = self.color

        created_at = self.created_at.isoformat()

        created_by: None | str
        if isinstance(self.created_by, UUID):
            created_by = str(self.created_by)
        else:
            created_by = self.created_by

        deprecated_at: None | str
        if isinstance(self.deprecated_at, datetime.datetime):
            deprecated_at = self.deprecated_at.isoformat()
        else:
            deprecated_at = self.deprecated_at

        description: None | str
        description = self.description

        display_name = self.display_name

        geo_binding = self.geo_binding.to_dict()

        geo_track_binding = self.geo_track_binding.to_dict()

        icon: None | str
        icon = self.icon

        id = str(self.id)

        name = self.name

        operational_config = self.operational_config.to_dict()

        parent_type: None | str
        parent_type = self.parent_type

        project_id: None | str
        if isinstance(self.project_id, UUID):
            project_id = str(self.project_id)
        else:
            project_id = self.project_id

        properties = []
        for properties_item_data in self.properties:
            properties_item = properties_item_data.to_dict()
            properties.append(properties_item)

        stratum = self.stratum

        summary_card = self.summary_card.to_dict()

        tenant_id: None | str
        if isinstance(self.tenant_id, UUID):
            tenant_id = str(self.tenant_id)
        else:
            tenant_id = self.tenant_id

        type_aliases = self.type_aliases

        updated_at = self.updated_at.isoformat()

        avatar_property: None | str | Unset
        if isinstance(self.avatar_property, Unset):
            avatar_property = UNSET
        else:
            avatar_property = self.avatar_property

        operation_types: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.operation_types, Unset):
            operation_types = []
            for operation_types_item_data in self.operation_types:
                operation_types_item = operation_types_item_data.to_dict()
                operation_types.append(operation_types_item)

        time_binding: dict[str, Any] | Unset = UNSET
        if not isinstance(self.time_binding, Unset):
            time_binding = self.time_binding.to_dict()

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "color": color,
                "created_at": created_at,
                "created_by": created_by,
                "deprecated_at": deprecated_at,
                "description": description,
                "display_name": display_name,
                "geo_binding": geo_binding,
                "geo_track_binding": geo_track_binding,
                "icon": icon,
                "id": id,
                "name": name,
                "operational_config": operational_config,
                "parent_type": parent_type,
                "project_id": project_id,
                "properties": properties,
                "stratum": stratum,
                "summary_card": summary_card,
                "tenant_id": tenant_id,
                "type_aliases": type_aliases,
                "updated_at": updated_at,
            }
        )
        if avatar_property is not UNSET:
            field_dict["avatar_property"] = avatar_property
        if operation_types is not UNSET:
            field_dict["operation_types"] = operation_types
        if time_binding is not UNSET:
            field_dict["time_binding"] = time_binding

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.entity_type_read_geo_binding import EntityTypeReadGeoBinding  # noqa: PLC0415
        from ..models.entity_type_read_geo_track_binding import EntityTypeReadGeoTrackBinding  # noqa: PLC0415
        from ..models.entity_type_read_operation_types_item import EntityTypeReadOperationTypesItem  # noqa: PLC0415
        from ..models.entity_type_read_operational_config import EntityTypeReadOperationalConfig  # noqa: PLC0415
        from ..models.entity_type_read_properties_item import EntityTypeReadPropertiesItem  # noqa: PLC0415
        from ..models.entity_type_read_summary_card import EntityTypeReadSummaryCard  # noqa: PLC0415
        from ..models.entity_type_read_time_binding import EntityTypeReadTimeBinding  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_color(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        color = _parse_color(d.pop("color"))

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        def _parse_created_by(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                created_by_type_0 = UUID(data)

                return created_by_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        created_by = _parse_created_by(d.pop("created_by"))

        def _parse_deprecated_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                deprecated_at_type_0 = datetime.datetime.fromisoformat(data)

                return deprecated_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        deprecated_at = _parse_deprecated_at(d.pop("deprecated_at"))

        def _parse_description(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        description = _parse_description(d.pop("description"))

        display_name = d.pop("display_name")

        geo_binding = EntityTypeReadGeoBinding.from_dict(d.pop("geo_binding"))

        geo_track_binding = EntityTypeReadGeoTrackBinding.from_dict(d.pop("geo_track_binding"))

        def _parse_icon(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        icon = _parse_icon(d.pop("icon"))

        id = UUID(d.pop("id"))

        name = d.pop("name")

        operational_config = EntityTypeReadOperationalConfig.from_dict(d.pop("operational_config"))

        def _parse_parent_type(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        parent_type = _parse_parent_type(d.pop("parent_type"))

        def _parse_project_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                project_id_type_0 = UUID(data)

                return project_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        project_id = _parse_project_id(d.pop("project_id"))

        properties = []
        _properties = d.pop("properties")
        for properties_item_data in _properties:
            properties_item = EntityTypeReadPropertiesItem.from_dict(properties_item_data)

            properties.append(properties_item)

        stratum = d.pop("stratum")

        summary_card = EntityTypeReadSummaryCard.from_dict(d.pop("summary_card"))

        def _parse_tenant_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                tenant_id_type_0 = UUID(data)

                return tenant_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        tenant_id = _parse_tenant_id(d.pop("tenant_id"))

        type_aliases = cast(list[str], d.pop("type_aliases"))

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        def _parse_avatar_property(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        avatar_property = _parse_avatar_property(d.pop("avatar_property", UNSET))

        _operation_types = d.pop("operation_types", UNSET)
        operation_types: list[EntityTypeReadOperationTypesItem] | Unset = UNSET
        if _operation_types is not UNSET:
            operation_types = []
            for operation_types_item_data in _operation_types:
                operation_types_item = EntityTypeReadOperationTypesItem.from_dict(operation_types_item_data)

                operation_types.append(operation_types_item)

        _time_binding = d.pop("time_binding", UNSET)
        time_binding: EntityTypeReadTimeBinding | Unset
        if isinstance(_time_binding, Unset):
            time_binding = UNSET
        else:
            time_binding = EntityTypeReadTimeBinding.from_dict(_time_binding)

        entity_type_read = cls(
            color=color,
            created_at=created_at,
            created_by=created_by,
            deprecated_at=deprecated_at,
            description=description,
            display_name=display_name,
            geo_binding=geo_binding,
            geo_track_binding=geo_track_binding,
            icon=icon,
            id=id,
            name=name,
            operational_config=operational_config,
            parent_type=parent_type,
            project_id=project_id,
            properties=properties,
            stratum=stratum,
            summary_card=summary_card,
            tenant_id=tenant_id,
            type_aliases=type_aliases,
            updated_at=updated_at,
            avatar_property=avatar_property,
            operation_types=operation_types,
            time_binding=time_binding,
        )

        entity_type_read.additional_properties = d
        return entity_type_read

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
