from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.relationship_endpoint_brief import RelationshipEndpointBrief


T = TypeVar("T", bound="RelationshipSummaryRow")


@_attrs_define
class RelationshipSummaryRow:
    """Compact relationship row: endpoints and interval, no properties or evidence.

    Attributes:
        from_entity_id (UUID):
        id (UUID):
        relationship_type (None | str): Relationship kind.
        to_entity_id (UUID):
        valid_from (datetime.datetime | None):
        valid_to (datetime.datetime | None):
        direction (None | str | Unset): Present only when the far endpoint could be loaded.
        entity_id (None | Unset | UUID): The far endpoint; conditional, as direction.
        entity_name (None | str | Unset):
        entity_project_id (None | Unset | UUID): Project that owns the far endpoint; conditional, as direction.
        entity_type (None | str | Unset):
        from_entity (None | RelationshipEndpointBrief | Unset):
        raw_from_entity_id (None | Unset | UUID):
        raw_to_entity_id (None | Unset | UUID):
        to_entity (None | RelationshipEndpointBrief | Unset):
    """

    from_entity_id: UUID
    id: UUID
    relationship_type: None | str
    to_entity_id: UUID
    valid_from: datetime.datetime | None
    valid_to: datetime.datetime | None
    direction: None | str | Unset = UNSET
    entity_id: None | Unset | UUID = UNSET
    entity_name: None | str | Unset = UNSET
    entity_project_id: None | Unset | UUID = UNSET
    entity_type: None | str | Unset = UNSET
    from_entity: None | RelationshipEndpointBrief | Unset = UNSET
    raw_from_entity_id: None | Unset | UUID = UNSET
    raw_to_entity_id: None | Unset | UUID = UNSET
    to_entity: None | RelationshipEndpointBrief | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.relationship_endpoint_brief import RelationshipEndpointBrief  # noqa: PLC0415

        from_entity_id = str(self.from_entity_id)

        id = str(self.id)

        relationship_type: None | str
        relationship_type = self.relationship_type

        to_entity_id = str(self.to_entity_id)

        valid_from: None | str
        if isinstance(self.valid_from, datetime.datetime):
            valid_from = self.valid_from.isoformat()
        else:
            valid_from = self.valid_from

        valid_to: None | str
        if isinstance(self.valid_to, datetime.datetime):
            valid_to = self.valid_to.isoformat()
        else:
            valid_to = self.valid_to

        direction: None | str | Unset
        if isinstance(self.direction, Unset):
            direction = UNSET
        else:
            direction = self.direction

        entity_id: None | str | Unset
        if isinstance(self.entity_id, Unset):
            entity_id = UNSET
        elif isinstance(self.entity_id, UUID):
            entity_id = str(self.entity_id)
        else:
            entity_id = self.entity_id

        entity_name: None | str | Unset
        if isinstance(self.entity_name, Unset):
            entity_name = UNSET
        else:
            entity_name = self.entity_name

        entity_project_id: None | str | Unset
        if isinstance(self.entity_project_id, Unset):
            entity_project_id = UNSET
        elif isinstance(self.entity_project_id, UUID):
            entity_project_id = str(self.entity_project_id)
        else:
            entity_project_id = self.entity_project_id

        entity_type: None | str | Unset
        if isinstance(self.entity_type, Unset):
            entity_type = UNSET
        else:
            entity_type = self.entity_type

        from_entity: dict[str, Any] | None | Unset
        if isinstance(self.from_entity, Unset):
            from_entity = UNSET
        elif isinstance(self.from_entity, RelationshipEndpointBrief):
            from_entity = self.from_entity.to_dict()
        else:
            from_entity = self.from_entity

        raw_from_entity_id: None | str | Unset
        if isinstance(self.raw_from_entity_id, Unset):
            raw_from_entity_id = UNSET
        elif isinstance(self.raw_from_entity_id, UUID):
            raw_from_entity_id = str(self.raw_from_entity_id)
        else:
            raw_from_entity_id = self.raw_from_entity_id

        raw_to_entity_id: None | str | Unset
        if isinstance(self.raw_to_entity_id, Unset):
            raw_to_entity_id = UNSET
        elif isinstance(self.raw_to_entity_id, UUID):
            raw_to_entity_id = str(self.raw_to_entity_id)
        else:
            raw_to_entity_id = self.raw_to_entity_id

        to_entity: dict[str, Any] | None | Unset
        if isinstance(self.to_entity, Unset):
            to_entity = UNSET
        elif isinstance(self.to_entity, RelationshipEndpointBrief):
            to_entity = self.to_entity.to_dict()
        else:
            to_entity = self.to_entity

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "from_entity_id": from_entity_id,
                "id": id,
                "relationship_type": relationship_type,
                "to_entity_id": to_entity_id,
                "valid_from": valid_from,
                "valid_to": valid_to,
            }
        )
        if direction is not UNSET:
            field_dict["direction"] = direction
        if entity_id is not UNSET:
            field_dict["entity_id"] = entity_id
        if entity_name is not UNSET:
            field_dict["entity_name"] = entity_name
        if entity_project_id is not UNSET:
            field_dict["entity_project_id"] = entity_project_id
        if entity_type is not UNSET:
            field_dict["entity_type"] = entity_type
        if from_entity is not UNSET:
            field_dict["from_entity"] = from_entity
        if raw_from_entity_id is not UNSET:
            field_dict["raw_from_entity_id"] = raw_from_entity_id
        if raw_to_entity_id is not UNSET:
            field_dict["raw_to_entity_id"] = raw_to_entity_id
        if to_entity is not UNSET:
            field_dict["to_entity"] = to_entity

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.relationship_endpoint_brief import RelationshipEndpointBrief  # noqa: PLC0415

        d = dict(src_dict)
        from_entity_id = UUID(d.pop("from_entity_id"))

        id = UUID(d.pop("id"))

        def _parse_relationship_type(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        relationship_type = _parse_relationship_type(d.pop("relationship_type"))

        to_entity_id = UUID(d.pop("to_entity_id"))

        def _parse_valid_from(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                valid_from_type_0 = datetime.datetime.fromisoformat(data)

                return valid_from_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        valid_from = _parse_valid_from(d.pop("valid_from"))

        def _parse_valid_to(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                valid_to_type_0 = datetime.datetime.fromisoformat(data)

                return valid_to_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        valid_to = _parse_valid_to(d.pop("valid_to"))

        def _parse_direction(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        direction = _parse_direction(d.pop("direction", UNSET))

        def _parse_entity_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                entity_id_type_0 = UUID(data)

                return entity_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        entity_id = _parse_entity_id(d.pop("entity_id", UNSET))

        def _parse_entity_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        entity_name = _parse_entity_name(d.pop("entity_name", UNSET))

        def _parse_entity_project_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                entity_project_id_type_0 = UUID(data)

                return entity_project_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        entity_project_id = _parse_entity_project_id(d.pop("entity_project_id", UNSET))

        def _parse_entity_type(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        entity_type = _parse_entity_type(d.pop("entity_type", UNSET))

        def _parse_from_entity(data: object) -> None | RelationshipEndpointBrief | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                from_entity_type_0 = RelationshipEndpointBrief.from_dict(data)

                return from_entity_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | RelationshipEndpointBrief | Unset, data)

        from_entity = _parse_from_entity(d.pop("from_entity", UNSET))

        def _parse_raw_from_entity_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                raw_from_entity_id_type_0 = UUID(data)

                return raw_from_entity_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        raw_from_entity_id = _parse_raw_from_entity_id(d.pop("raw_from_entity_id", UNSET))

        def _parse_raw_to_entity_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                raw_to_entity_id_type_0 = UUID(data)

                return raw_to_entity_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        raw_to_entity_id = _parse_raw_to_entity_id(d.pop("raw_to_entity_id", UNSET))

        def _parse_to_entity(data: object) -> None | RelationshipEndpointBrief | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                to_entity_type_0 = RelationshipEndpointBrief.from_dict(data)

                return to_entity_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | RelationshipEndpointBrief | Unset, data)

        to_entity = _parse_to_entity(d.pop("to_entity", UNSET))

        relationship_summary_row = cls(
            from_entity_id=from_entity_id,
            id=id,
            relationship_type=relationship_type,
            to_entity_id=to_entity_id,
            valid_from=valid_from,
            valid_to=valid_to,
            direction=direction,
            entity_id=entity_id,
            entity_name=entity_name,
            entity_project_id=entity_project_id,
            entity_type=entity_type,
            from_entity=from_entity,
            raw_from_entity_id=raw_from_entity_id,
            raw_to_entity_id=raw_to_entity_id,
            to_entity=to_entity,
        )

        relationship_summary_row.additional_properties = d
        return relationship_summary_row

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
