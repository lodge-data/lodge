from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.relationship_row_properties import RelationshipRowProperties


T = TypeVar("T", bound="RelationshipRow")


@_attrs_define
class RelationshipRow:
    """A row from ``GET /ontology/relationships``.

    Deliberately leaner than :class:`EntityRelationshipRow`: this read has
    no queried entity to orient against and does not join the endpoints,
    so there are no endpoint briefs and no valid interval. Resolve names
    and types with ``getEntity`` on the two ids, or use the per-entity
    read, which carries them.

        Attributes:
            from_entity_id (UUID): Canonical source entity id.
            id (UUID):
            to_entity_id (UUID): Canonical target entity id.
            properties (RelationshipRowProperties | Unset): Caller-defined; deliberately untyped.
            relationship_type (None | str | Unset): Relationship kind.
    """

    from_entity_id: UUID
    id: UUID
    to_entity_id: UUID
    properties: RelationshipRowProperties | Unset = UNSET
    relationship_type: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from_entity_id = str(self.from_entity_id)

        id = str(self.id)

        to_entity_id = str(self.to_entity_id)

        properties: dict[str, Any] | Unset = UNSET
        if not isinstance(self.properties, Unset):
            properties = self.properties.to_dict()

        relationship_type: None | str | Unset
        if isinstance(self.relationship_type, Unset):
            relationship_type = UNSET
        else:
            relationship_type = self.relationship_type

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "from_entity_id": from_entity_id,
                "id": id,
                "to_entity_id": to_entity_id,
            }
        )
        if properties is not UNSET:
            field_dict["properties"] = properties
        if relationship_type is not UNSET:
            field_dict["relationship_type"] = relationship_type

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.relationship_row_properties import RelationshipRowProperties  # noqa: PLC0415

        d = dict(src_dict)
        from_entity_id = UUID(d.pop("from_entity_id"))

        id = UUID(d.pop("id"))

        to_entity_id = UUID(d.pop("to_entity_id"))

        _properties = d.pop("properties", UNSET)
        properties: RelationshipRowProperties | Unset
        if isinstance(_properties, Unset):
            properties = UNSET
        else:
            properties = RelationshipRowProperties.from_dict(_properties)

        def _parse_relationship_type(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        relationship_type = _parse_relationship_type(d.pop("relationship_type", UNSET))

        relationship_row = cls(
            from_entity_id=from_entity_id,
            id=id,
            to_entity_id=to_entity_id,
            properties=properties,
            relationship_type=relationship_type,
        )

        relationship_row.additional_properties = d
        return relationship_row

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
