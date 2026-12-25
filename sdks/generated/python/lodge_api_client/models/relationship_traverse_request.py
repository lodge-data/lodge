from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.relationship_traverse_request_direction import RelationshipTraverseRequestDirection
from ..models.relationship_traverse_request_view import RelationshipTraverseRequestView
from ..types import UNSET, Unset

T = TypeVar("T", bound="RelationshipTraverseRequest")


@_attrs_define
class RelationshipTraverseRequest:
    """
    Attributes:
        relationship_types (list[str]): Allowlist: only relationships of these types are walked and returned.
        start_entity_ids (list[UUID]): Entities the walk starts from (depth 0). Ids the caller cannot read are ignored.
        direction (RelationshipTraverseRequestDirection | Unset): "out" follows relationships from their source to their
            target, "in" follows them from target to source, "both" follows either. Default:
            RelationshipTraverseRequestDirection.OUT.
        entity_types (list[str] | None | Unset): When set, every entity on the walk, the start entities included, must
            be of one of these types, and an edge is returned only when both its ends are.
        include_entities (bool | Unset): Return the id, type and name of every entity reached. Default: True.
        max_depth (int | Unset): Hops from the start entities. Default: 3.
        max_edges (int | Unset): Most edges to return. Reaching it sets truncated. Default: 1000.
        valid_at (datetime.datetime | None | Unset):
        valid_from (datetime.datetime | None | Unset):
        valid_to (datetime.datetime | None | Unset):
        view (RelationshipTraverseRequestView | Unset): "summary" omits edge properties and evidence, as in the
            relationship batch. Default: RelationshipTraverseRequestView.SUMMARY.
    """

    relationship_types: list[str]
    start_entity_ids: list[UUID]
    direction: RelationshipTraverseRequestDirection | Unset = RelationshipTraverseRequestDirection.OUT
    entity_types: list[str] | None | Unset = UNSET
    include_entities: bool | Unset = True
    max_depth: int | Unset = 3
    max_edges: int | Unset = 1000
    valid_at: datetime.datetime | None | Unset = UNSET
    valid_from: datetime.datetime | None | Unset = UNSET
    valid_to: datetime.datetime | None | Unset = UNSET
    view: RelationshipTraverseRequestView | Unset = RelationshipTraverseRequestView.SUMMARY
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        relationship_types = self.relationship_types

        start_entity_ids = []
        for start_entity_ids_item_data in self.start_entity_ids:
            start_entity_ids_item = str(start_entity_ids_item_data)
            start_entity_ids.append(start_entity_ids_item)

        direction: str | Unset = UNSET
        if not isinstance(self.direction, Unset):
            direction = self.direction.value

        entity_types: list[str] | None | Unset
        if isinstance(self.entity_types, Unset):
            entity_types = UNSET
        elif isinstance(self.entity_types, list):
            entity_types = self.entity_types

        else:
            entity_types = self.entity_types

        include_entities = self.include_entities

        max_depth = self.max_depth

        max_edges = self.max_edges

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

        view: str | Unset = UNSET
        if not isinstance(self.view, Unset):
            view = self.view.value

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "relationship_types": relationship_types,
                "start_entity_ids": start_entity_ids,
            }
        )
        if direction is not UNSET:
            field_dict["direction"] = direction
        if entity_types is not UNSET:
            field_dict["entity_types"] = entity_types
        if include_entities is not UNSET:
            field_dict["include_entities"] = include_entities
        if max_depth is not UNSET:
            field_dict["max_depth"] = max_depth
        if max_edges is not UNSET:
            field_dict["max_edges"] = max_edges
        if valid_at is not UNSET:
            field_dict["valid_at"] = valid_at
        if valid_from is not UNSET:
            field_dict["valid_from"] = valid_from
        if valid_to is not UNSET:
            field_dict["valid_to"] = valid_to
        if view is not UNSET:
            field_dict["view"] = view

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        relationship_types = cast(list[str], d.pop("relationship_types"))

        start_entity_ids = []
        _start_entity_ids = d.pop("start_entity_ids")
        for start_entity_ids_item_data in _start_entity_ids:
            start_entity_ids_item = UUID(start_entity_ids_item_data)

            start_entity_ids.append(start_entity_ids_item)

        _direction = d.pop("direction", UNSET)
        direction: RelationshipTraverseRequestDirection | Unset
        if isinstance(_direction, Unset):
            direction = UNSET
        else:
            direction = RelationshipTraverseRequestDirection(_direction)

        def _parse_entity_types(data: object) -> list[str] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                entity_types_type_0 = cast(list[str], data)

                return entity_types_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[str] | None | Unset, data)

        entity_types = _parse_entity_types(d.pop("entity_types", UNSET))

        include_entities = d.pop("include_entities", UNSET)

        max_depth = d.pop("max_depth", UNSET)

        max_edges = d.pop("max_edges", UNSET)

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

        _view = d.pop("view", UNSET)
        view: RelationshipTraverseRequestView | Unset
        if isinstance(_view, Unset):
            view = UNSET
        else:
            view = RelationshipTraverseRequestView(_view)

        relationship_traverse_request = cls(
            relationship_types=relationship_types,
            start_entity_ids=start_entity_ids,
            direction=direction,
            entity_types=entity_types,
            include_entities=include_entities,
            max_depth=max_depth,
            max_edges=max_edges,
            valid_at=valid_at,
            valid_from=valid_from,
            valid_to=valid_to,
            view=view,
        )

        relationship_traverse_request.additional_properties = d
        return relationship_traverse_request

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
