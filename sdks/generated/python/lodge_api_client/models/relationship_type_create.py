from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.relationship_type_create_inference_policy import RelationshipTypeCreateInferencePolicy
    from ..models.relationship_type_create_properties_item import RelationshipTypeCreatePropertiesItem


T = TypeVar("T", bound="RelationshipTypeCreate")


@_attrs_define
class RelationshipTypeCreate:
    """
    Attributes:
        cardinality (str): One of ['many_to_many', 'many_to_one', 'one_to_many', 'one_to_one'].
        display_name (str):
        from_entity_type (str): Name of an entity type in the same project's library, or '*' for any type.
        name (str): Stable identifier — lowercase letters, digits, underscores; first char a letter (e.g. 'works_at').
        project_id (UUID): Project that owns this ontology relationship type.
        to_entity_type (str):
        description (None | str | Unset):
        from_type_project_id (None | Unset | UUID): Project that owns the source entity type, when it is not this
            project. It must be a project of the same organization that you can read.
        identifies_same_entity (bool | Unset): Resolver matches of this type identify the same person or object.
            Default: False.
        inference_enabled (bool | Unset):  Default: False.
        inference_policy (RelationshipTypeCreateInferencePolicy | Unset):
        predicate_aliases (list[str] | None | Unset):
        properties (list[RelationshipTypeCreatePropertiesItem] | Unset):
        qualifier_discriminators (list[str] | None | Unset):
        to_type_project_id (None | Unset | UUID): Project that owns the target entity type, when it is not this project.
    """

    cardinality: str
    display_name: str
    from_entity_type: str
    name: str
    project_id: UUID
    to_entity_type: str
    description: None | str | Unset = UNSET
    from_type_project_id: None | Unset | UUID = UNSET
    identifies_same_entity: bool | Unset = False
    inference_enabled: bool | Unset = False
    inference_policy: RelationshipTypeCreateInferencePolicy | Unset = UNSET
    predicate_aliases: list[str] | None | Unset = UNSET
    properties: list[RelationshipTypeCreatePropertiesItem] | Unset = UNSET
    qualifier_discriminators: list[str] | None | Unset = UNSET
    to_type_project_id: None | Unset | UUID = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        cardinality = self.cardinality

        display_name = self.display_name

        from_entity_type = self.from_entity_type

        name = self.name

        project_id = str(self.project_id)

        to_entity_type = self.to_entity_type

        description: None | str | Unset
        if isinstance(self.description, Unset):
            description = UNSET
        else:
            description = self.description

        from_type_project_id: None | str | Unset
        if isinstance(self.from_type_project_id, Unset):
            from_type_project_id = UNSET
        elif isinstance(self.from_type_project_id, UUID):
            from_type_project_id = str(self.from_type_project_id)
        else:
            from_type_project_id = self.from_type_project_id

        identifies_same_entity = self.identifies_same_entity

        inference_enabled = self.inference_enabled

        inference_policy: dict[str, Any] | Unset = UNSET
        if not isinstance(self.inference_policy, Unset):
            inference_policy = self.inference_policy.to_dict()

        predicate_aliases: list[str] | None | Unset
        if isinstance(self.predicate_aliases, Unset):
            predicate_aliases = UNSET
        elif isinstance(self.predicate_aliases, list):
            predicate_aliases = self.predicate_aliases

        else:
            predicate_aliases = self.predicate_aliases

        properties: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.properties, Unset):
            properties = []
            for properties_item_data in self.properties:
                properties_item = properties_item_data.to_dict()
                properties.append(properties_item)

        qualifier_discriminators: list[str] | None | Unset
        if isinstance(self.qualifier_discriminators, Unset):
            qualifier_discriminators = UNSET
        elif isinstance(self.qualifier_discriminators, list):
            qualifier_discriminators = self.qualifier_discriminators

        else:
            qualifier_discriminators = self.qualifier_discriminators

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
                "display_name": display_name,
                "from_entity_type": from_entity_type,
                "name": name,
                "project_id": project_id,
                "to_entity_type": to_entity_type,
            }
        )
        if description is not UNSET:
            field_dict["description"] = description
        if from_type_project_id is not UNSET:
            field_dict["from_type_project_id"] = from_type_project_id
        if identifies_same_entity is not UNSET:
            field_dict["identifies_same_entity"] = identifies_same_entity
        if inference_enabled is not UNSET:
            field_dict["inference_enabled"] = inference_enabled
        if inference_policy is not UNSET:
            field_dict["inference_policy"] = inference_policy
        if predicate_aliases is not UNSET:
            field_dict["predicate_aliases"] = predicate_aliases
        if properties is not UNSET:
            field_dict["properties"] = properties
        if qualifier_discriminators is not UNSET:
            field_dict["qualifier_discriminators"] = qualifier_discriminators
        if to_type_project_id is not UNSET:
            field_dict["to_type_project_id"] = to_type_project_id

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.relationship_type_create_inference_policy import RelationshipTypeCreateInferencePolicy  # noqa: PLC0415
        from ..models.relationship_type_create_properties_item import RelationshipTypeCreatePropertiesItem  # noqa: PLC0415

        d = dict(src_dict)
        cardinality = d.pop("cardinality")

        display_name = d.pop("display_name")

        from_entity_type = d.pop("from_entity_type")

        name = d.pop("name")

        project_id = UUID(d.pop("project_id"))

        to_entity_type = d.pop("to_entity_type")

        def _parse_description(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        description = _parse_description(d.pop("description", UNSET))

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

        identifies_same_entity = d.pop("identifies_same_entity", UNSET)

        inference_enabled = d.pop("inference_enabled", UNSET)

        _inference_policy = d.pop("inference_policy", UNSET)
        inference_policy: RelationshipTypeCreateInferencePolicy | Unset
        if isinstance(_inference_policy, Unset):
            inference_policy = UNSET
        else:
            inference_policy = RelationshipTypeCreateInferencePolicy.from_dict(_inference_policy)

        def _parse_predicate_aliases(data: object) -> list[str] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                predicate_aliases_type_0 = cast(list[str], data)

                return predicate_aliases_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[str] | None | Unset, data)

        predicate_aliases = _parse_predicate_aliases(d.pop("predicate_aliases", UNSET))

        _properties = d.pop("properties", UNSET)
        properties: list[RelationshipTypeCreatePropertiesItem] | Unset = UNSET
        if _properties is not UNSET:
            properties = []
            for properties_item_data in _properties:
                properties_item = RelationshipTypeCreatePropertiesItem.from_dict(properties_item_data)

                properties.append(properties_item)

        def _parse_qualifier_discriminators(data: object) -> list[str] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                qualifier_discriminators_type_0 = cast(list[str], data)

                return qualifier_discriminators_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[str] | None | Unset, data)

        qualifier_discriminators = _parse_qualifier_discriminators(d.pop("qualifier_discriminators", UNSET))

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

        relationship_type_create = cls(
            cardinality=cardinality,
            display_name=display_name,
            from_entity_type=from_entity_type,
            name=name,
            project_id=project_id,
            to_entity_type=to_entity_type,
            description=description,
            from_type_project_id=from_type_project_id,
            identifies_same_entity=identifies_same_entity,
            inference_enabled=inference_enabled,
            inference_policy=inference_policy,
            predicate_aliases=predicate_aliases,
            properties=properties,
            qualifier_discriminators=qualifier_discriminators,
            to_type_project_id=to_type_project_id,
        )

        relationship_type_create.additional_properties = d
        return relationship_type_create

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
