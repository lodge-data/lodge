from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.relationship_type_update_inference_policy_type_0 import RelationshipTypeUpdateInferencePolicyType0
    from ..models.relationship_type_update_properties_type_0_item import RelationshipTypeUpdatePropertiesType0Item


T = TypeVar("T", bound="RelationshipTypeUpdate")


@_attrs_define
class RelationshipTypeUpdate:
    """Partial update — ``None`` = "don't touch". Cannot rotate
    ``name`` / scope columns (scope-immutable).

        Attributes:
            cardinality (None | str | Unset):
            description (None | str | Unset):
            display_name (None | str | Unset):
            from_entity_type (None | str | Unset):
            inference_enabled (bool | None | Unset):
            inference_policy (None | RelationshipTypeUpdateInferencePolicyType0 | Unset):
            predicate_aliases (list[str] | None | Unset):
            properties (list[RelationshipTypeUpdatePropertiesType0Item] | None | Unset):
            qualifier_discriminators (list[str] | None | Unset):
            to_entity_type (None | str | Unset):
    """

    cardinality: None | str | Unset = UNSET
    description: None | str | Unset = UNSET
    display_name: None | str | Unset = UNSET
    from_entity_type: None | str | Unset = UNSET
    inference_enabled: bool | None | Unset = UNSET
    inference_policy: None | RelationshipTypeUpdateInferencePolicyType0 | Unset = UNSET
    predicate_aliases: list[str] | None | Unset = UNSET
    properties: list[RelationshipTypeUpdatePropertiesType0Item] | None | Unset = UNSET
    qualifier_discriminators: list[str] | None | Unset = UNSET
    to_entity_type: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.relationship_type_update_inference_policy_type_0 import RelationshipTypeUpdateInferencePolicyType0  # noqa: PLC0415

        cardinality: None | str | Unset
        if isinstance(self.cardinality, Unset):
            cardinality = UNSET
        else:
            cardinality = self.cardinality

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

        from_entity_type: None | str | Unset
        if isinstance(self.from_entity_type, Unset):
            from_entity_type = UNSET
        else:
            from_entity_type = self.from_entity_type

        inference_enabled: bool | None | Unset
        if isinstance(self.inference_enabled, Unset):
            inference_enabled = UNSET
        else:
            inference_enabled = self.inference_enabled

        inference_policy: dict[str, Any] | None | Unset
        if isinstance(self.inference_policy, Unset):
            inference_policy = UNSET
        elif isinstance(self.inference_policy, RelationshipTypeUpdateInferencePolicyType0):
            inference_policy = self.inference_policy.to_dict()
        else:
            inference_policy = self.inference_policy

        predicate_aliases: list[str] | None | Unset
        if isinstance(self.predicate_aliases, Unset):
            predicate_aliases = UNSET
        elif isinstance(self.predicate_aliases, list):
            predicate_aliases = self.predicate_aliases

        else:
            predicate_aliases = self.predicate_aliases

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

        qualifier_discriminators: list[str] | None | Unset
        if isinstance(self.qualifier_discriminators, Unset):
            qualifier_discriminators = UNSET
        elif isinstance(self.qualifier_discriminators, list):
            qualifier_discriminators = self.qualifier_discriminators

        else:
            qualifier_discriminators = self.qualifier_discriminators

        to_entity_type: None | str | Unset
        if isinstance(self.to_entity_type, Unset):
            to_entity_type = UNSET
        else:
            to_entity_type = self.to_entity_type

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if cardinality is not UNSET:
            field_dict["cardinality"] = cardinality
        if description is not UNSET:
            field_dict["description"] = description
        if display_name is not UNSET:
            field_dict["display_name"] = display_name
        if from_entity_type is not UNSET:
            field_dict["from_entity_type"] = from_entity_type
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
        if to_entity_type is not UNSET:
            field_dict["to_entity_type"] = to_entity_type

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.relationship_type_update_inference_policy_type_0 import RelationshipTypeUpdateInferencePolicyType0  # noqa: PLC0415
        from ..models.relationship_type_update_properties_type_0_item import RelationshipTypeUpdatePropertiesType0Item  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_cardinality(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        cardinality = _parse_cardinality(d.pop("cardinality", UNSET))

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

        def _parse_from_entity_type(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        from_entity_type = _parse_from_entity_type(d.pop("from_entity_type", UNSET))

        def _parse_inference_enabled(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        inference_enabled = _parse_inference_enabled(d.pop("inference_enabled", UNSET))

        def _parse_inference_policy(data: object) -> None | RelationshipTypeUpdateInferencePolicyType0 | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                inference_policy_type_0 = RelationshipTypeUpdateInferencePolicyType0.from_dict(data)

                return inference_policy_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | RelationshipTypeUpdateInferencePolicyType0 | Unset, data)

        inference_policy = _parse_inference_policy(d.pop("inference_policy", UNSET))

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

        def _parse_properties(data: object) -> list[RelationshipTypeUpdatePropertiesType0Item] | None | Unset:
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
                    properties_type_0_item = RelationshipTypeUpdatePropertiesType0Item.from_dict(
                        properties_type_0_item_data
                    )

                    properties_type_0.append(properties_type_0_item)

                return properties_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[RelationshipTypeUpdatePropertiesType0Item] | None | Unset, data)

        properties = _parse_properties(d.pop("properties", UNSET))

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

        def _parse_to_entity_type(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        to_entity_type = _parse_to_entity_type(d.pop("to_entity_type", UNSET))

        relationship_type_update = cls(
            cardinality=cardinality,
            description=description,
            display_name=display_name,
            from_entity_type=from_entity_type,
            inference_enabled=inference_enabled,
            inference_policy=inference_policy,
            predicate_aliases=predicate_aliases,
            properties=properties,
            qualifier_discriminators=qualifier_discriminators,
            to_entity_type=to_entity_type,
        )

        relationship_type_update.additional_properties = d
        return relationship_type_update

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
