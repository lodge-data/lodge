from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.entity_relationship_row import EntityRelationshipRow
    from ..models.relationship_window import RelationshipWindow


T = TypeVar("T", bound="EntityRelationshipsResponse")


@_attrs_define
class EntityRelationshipsResponse:
    """
    Attributes:
        entity_id (UUID):
        relationships (list[EntityRelationshipRow]):
        relationships_window (RelationshipWindow): Mirrors ``RelationshipReadModelWindow.meta()``.
        redirect (bool | Unset):  Default: False.
        requested_id (None | Unset | UUID):
        valid_at (datetime.datetime | None | Unset):
        valid_from (datetime.datetime | None | Unset):
        valid_to (datetime.datetime | None | Unset):
    """

    entity_id: UUID
    relationships: list[EntityRelationshipRow]
    relationships_window: RelationshipWindow
    redirect: bool | Unset = False
    requested_id: None | Unset | UUID = UNSET
    valid_at: datetime.datetime | None | Unset = UNSET
    valid_from: datetime.datetime | None | Unset = UNSET
    valid_to: datetime.datetime | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        entity_id = str(self.entity_id)

        relationships = []
        for relationships_item_data in self.relationships:
            relationships_item = relationships_item_data.to_dict()
            relationships.append(relationships_item)

        relationships_window = self.relationships_window.to_dict()

        redirect = self.redirect

        requested_id: None | str | Unset
        if isinstance(self.requested_id, Unset):
            requested_id = UNSET
        elif isinstance(self.requested_id, UUID):
            requested_id = str(self.requested_id)
        else:
            requested_id = self.requested_id

        valid_at: None | str | Unset
        if isinstance(self.valid_at, Unset):
            valid_at = UNSET
        elif isinstance(self.valid_at, datetime.datetime):
            valid_at = self.valid_at.isoformat()
        else:
            valid_at = self.valid_at

        valid_from: None | str | Unset
        if isinstance(self.valid_from, Unset):
            valid_from = UNSET
        elif isinstance(self.valid_from, datetime.datetime):
            valid_from = self.valid_from.isoformat()
        else:
            valid_from = self.valid_from

        valid_to: None | str | Unset
        if isinstance(self.valid_to, Unset):
            valid_to = UNSET
        elif isinstance(self.valid_to, datetime.datetime):
            valid_to = self.valid_to.isoformat()
        else:
            valid_to = self.valid_to

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "entity_id": entity_id,
                "relationships": relationships,
                "relationships_window": relationships_window,
            }
        )
        if redirect is not UNSET:
            field_dict["redirect"] = redirect
        if requested_id is not UNSET:
            field_dict["requested_id"] = requested_id
        if valid_at is not UNSET:
            field_dict["valid_at"] = valid_at
        if valid_from is not UNSET:
            field_dict["valid_from"] = valid_from
        if valid_to is not UNSET:
            field_dict["valid_to"] = valid_to

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.entity_relationship_row import EntityRelationshipRow  # noqa: PLC0415
        from ..models.relationship_window import RelationshipWindow  # noqa: PLC0415

        d = dict(src_dict)
        entity_id = UUID(d.pop("entity_id"))

        relationships = []
        _relationships = d.pop("relationships")
        for relationships_item_data in _relationships:
            relationships_item = EntityRelationshipRow.from_dict(relationships_item_data)

            relationships.append(relationships_item)

        relationships_window = RelationshipWindow.from_dict(d.pop("relationships_window"))

        redirect = d.pop("redirect", UNSET)

        def _parse_requested_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                requested_id_type_0 = UUID(data)

                return requested_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        requested_id = _parse_requested_id(d.pop("requested_id", UNSET))

        def _parse_valid_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                valid_at_type_0 = datetime.datetime.fromisoformat(data)

                return valid_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        valid_at = _parse_valid_at(d.pop("valid_at", UNSET))

        def _parse_valid_from(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                valid_from_type_0 = datetime.datetime.fromisoformat(data)

                return valid_from_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        valid_from = _parse_valid_from(d.pop("valid_from", UNSET))

        def _parse_valid_to(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                valid_to_type_0 = datetime.datetime.fromisoformat(data)

                return valid_to_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        valid_to = _parse_valid_to(d.pop("valid_to", UNSET))

        entity_relationships_response = cls(
            entity_id=entity_id,
            relationships=relationships,
            relationships_window=relationships_window,
            redirect=redirect,
            requested_id=requested_id,
            valid_at=valid_at,
            valid_from=valid_from,
            valid_to=valid_to,
        )

        entity_relationships_response.additional_properties = d
        return entity_relationships_response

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
