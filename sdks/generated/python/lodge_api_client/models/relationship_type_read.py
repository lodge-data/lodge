from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.relationship_type_read_inference_policy import RelationshipTypeReadInferencePolicy
    from ..models.relationship_type_read_properties_item import RelationshipTypeReadPropertiesItem


T = TypeVar("T", bound="RelationshipTypeRead")


@_attrs_define
class RelationshipTypeRead:
    """
    Attributes:
        cardinality (str):
        created_at (datetime.datetime):
        created_by (None | UUID):
        deprecated_at (datetime.datetime | None):
        description (None | str):
        display_name (str):
        from_entity_type (str):
        id (UUID):
        identifies_same_entity (bool):
        inference_enabled (bool):
        inference_policy (RelationshipTypeReadInferencePolicy):
        name (str):
        predicate_aliases (list[str]):
        project_id (None | UUID):
        properties (list[RelationshipTypeReadPropertiesItem]):
        qualifier_discriminators (list[str]):
        tenant_id (None | UUID):
        to_entity_type (str):
        updated_at (datetime.datetime):
        from_type_project_id (None | Unset | UUID):
        to_type_project_id (None | Unset | UUID):
    """

    cardinality: str
    created_at: datetime.datetime
    created_by: None | UUID
    deprecated_at: datetime.datetime | None
    description: None | str
    display_name: str
    from_entity_type: str
    id: UUID
    identifies_same_entity: bool
    inference_enabled: bool
    inference_policy: RelationshipTypeReadInferencePolicy
    name: str
    predicate_aliases: list[str]
    project_id: None | UUID
    properties: list[RelationshipTypeReadPropertiesItem]
    qualifier_discriminators: list[str]
    tenant_id: None | UUID
    to_entity_type: str
    updated_at: datetime.datetime
    from_type_project_id: None | Unset | UUID = UNSET
    to_type_project_id: None | Unset | UUID = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        cardinality = self.cardinality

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

        from_entity_type = self.from_entity_type

        id = str(self.id)

        identifies_same_entity = self.identifies_same_entity

        inference_enabled = self.inference_enabled

        inference_policy = self.inference_policy.to_dict()

        name = self.name

        predicate_aliases = self.predicate_aliases

        project_id: None | str
        if isinstance(self.project_id, UUID):
            project_id = str(self.project_id)
        else:
            project_id = self.project_id

        properties = []
        for properties_item_data in self.properties:
            properties_item = properties_item_data.to_dict()
            properties.append(properties_item)

        qualifier_discriminators = self.qualifier_discriminators

        tenant_id: None | str
        if isinstance(self.tenant_id, UUID):
            tenant_id = str(self.tenant_id)
        else:
            tenant_id = self.tenant_id

        to_entity_type = self.to_entity_type

        updated_at = self.updated_at.isoformat()

        from_type_project_id: None | str | Unset
        if isinstance(self.from_type_project_id, Unset):
            from_type_project_id = UNSET
        elif isinstance(self.from_type_project_id, UUID):
            from_type_project_id = str(self.from_type_project_id)
        else:
            from_type_project_id = self.from_type_project_id

        to_type_project_id: None | str | Unset
        if isinstance(self.to_type_project_id, Unset):
            to_type_project_id = UNSET
        elif isinstance(self.to_type_project_id, UUID):
            to_type_project_id = str(self.to_type_project_id)
        else:
            to_type_project_id = self.to_type_project_id

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "cardinality": cardinality,
                "created_at": created_at,
                "created_by": created_by,
                "deprecated_at": deprecated_at,
                "description": description,
                "display_name": display_name,
                "from_entity_type": from_entity_type,
                "id": id,
                "identifies_same_entity": identifies_same_entity,
                "inference_enabled": inference_enabled,
                "inference_policy": inference_policy,
                "name": name,
                "predicate_aliases": predicate_aliases,
                "project_id": project_id,
                "properties": properties,
                "qualifier_discriminators": qualifier_discriminators,
                "tenant_id": tenant_id,
                "to_entity_type": to_entity_type,
                "updated_at": updated_at,
            }
        )
        if from_type_project_id is not UNSET:
            field_dict["from_type_project_id"] = from_type_project_id
        if to_type_project_id is not UNSET:
            field_dict["to_type_project_id"] = to_type_project_id

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.relationship_type_read_inference_policy import RelationshipTypeReadInferencePolicy  # noqa: PLC0415
        from ..models.relationship_type_read_properties_item import RelationshipTypeReadPropertiesItem  # noqa: PLC0415

        d = dict(src_dict)
        cardinality = d.pop("cardinality")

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

        from_entity_type = d.pop("from_entity_type")

        id = UUID(d.pop("id"))

        identifies_same_entity = d.pop("identifies_same_entity")

        inference_enabled = d.pop("inference_enabled")

        inference_policy = RelationshipTypeReadInferencePolicy.from_dict(d.pop("inference_policy"))

        name = d.pop("name")

        predicate_aliases = cast(list[str], d.pop("predicate_aliases"))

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
            properties_item = RelationshipTypeReadPropertiesItem.from_dict(properties_item_data)

            properties.append(properties_item)

        qualifier_discriminators = cast(list[str], d.pop("qualifier_discriminators"))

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

        to_entity_type = d.pop("to_entity_type")

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        def _parse_from_type_project_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                from_type_project_id_type_0 = UUID(data)

                return from_type_project_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        from_type_project_id = _parse_from_type_project_id(d.pop("from_type_project_id", UNSET))

        def _parse_to_type_project_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                to_type_project_id_type_0 = UUID(data)

                return to_type_project_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        to_type_project_id = _parse_to_type_project_id(d.pop("to_type_project_id", UNSET))

        relationship_type_read = cls(
            cardinality=cardinality,
            created_at=created_at,
            created_by=created_by,
            deprecated_at=deprecated_at,
            description=description,
            display_name=display_name,
            from_entity_type=from_entity_type,
            id=id,
            identifies_same_entity=identifies_same_entity,
            inference_enabled=inference_enabled,
            inference_policy=inference_policy,
            name=name,
            predicate_aliases=predicate_aliases,
            project_id=project_id,
            properties=properties,
            qualifier_discriminators=qualifier_discriminators,
            tenant_id=tenant_id,
            to_entity_type=to_entity_type,
            updated_at=updated_at,
            from_type_project_id=from_type_project_id,
            to_type_project_id=to_type_project_id,
        )

        relationship_type_read.additional_properties = d
        return relationship_type_read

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
