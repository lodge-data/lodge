from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.relationship_traversal_truncated_reason_type_0 import RelationshipTraversalTruncatedReasonType0
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.traversed_entity import TraversedEntity
    from ..models.traversed_relationship_row import TraversedRelationshipRow


T = TypeVar("T", bound="RelationshipTraversal")


@_attrs_define
class RelationshipTraversal:
    """
    Attributes:
        depth_reached (int): Deepest hop that returned an edge; 0 when none.
        edges (list[TraversedRelationshipRow]): Each relationship once, in the order the walk found it (depth, then
            recency).
        entities (list[TraversedEntity]): Every entity reached, start entities first; empty unless include_entities.
        start_entity_ids (list[UUID]): The requested start entities the caller may read, in request order.
        truncated (bool): True when a bound stopped the walk with more to read.
        truncated_reason (None | RelationshipTraversalTruncatedReasonType0 | Unset): "max_edges" when the edge cap cut
            the walk short, "max_depth" when edges remain beyond the last hop.
    """

    depth_reached: int
    edges: list[TraversedRelationshipRow]
    entities: list[TraversedEntity]
    start_entity_ids: list[UUID]
    truncated: bool
    truncated_reason: None | RelationshipTraversalTruncatedReasonType0 | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        depth_reached = self.depth_reached

        edges = []
        for edges_item_data in self.edges:
            edges_item = edges_item_data.to_dict()
            edges.append(edges_item)

        entities = []
        for entities_item_data in self.entities:
            entities_item = entities_item_data.to_dict()
            entities.append(entities_item)

        start_entity_ids = []
        for start_entity_ids_item_data in self.start_entity_ids:
            start_entity_ids_item = str(start_entity_ids_item_data)
            start_entity_ids.append(start_entity_ids_item)

        truncated = self.truncated

        truncated_reason: None | str | Unset
        if isinstance(self.truncated_reason, Unset):
            truncated_reason = UNSET
        elif isinstance(self.truncated_reason, RelationshipTraversalTruncatedReasonType0):
            truncated_reason = self.truncated_reason.value
        else:
            truncated_reason = self.truncated_reason

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "depth_reached": depth_reached,
                "edges": edges,
                "entities": entities,
                "start_entity_ids": start_entity_ids,
                "truncated": truncated,
            }
        )
        if truncated_reason is not UNSET:
            field_dict["truncated_reason"] = truncated_reason

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.traversed_entity import TraversedEntity  # noqa: PLC0415
        from ..models.traversed_relationship_row import TraversedRelationshipRow  # noqa: PLC0415

        d = dict(src_dict)
        depth_reached = d.pop("depth_reached")

        edges = []
        _edges = d.pop("edges")
        for edges_item_data in _edges:
            edges_item = TraversedRelationshipRow.from_dict(edges_item_data)

            edges.append(edges_item)

        entities = []
        _entities = d.pop("entities")
        for entities_item_data in _entities:
            entities_item = TraversedEntity.from_dict(entities_item_data)

            entities.append(entities_item)

        start_entity_ids = []
        _start_entity_ids = d.pop("start_entity_ids")
        for start_entity_ids_item_data in _start_entity_ids:
            start_entity_ids_item = UUID(start_entity_ids_item_data)

            start_entity_ids.append(start_entity_ids_item)

        truncated = d.pop("truncated")

        def _parse_truncated_reason(data: object) -> None | RelationshipTraversalTruncatedReasonType0 | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                truncated_reason_type_0 = RelationshipTraversalTruncatedReasonType0(data)

                return truncated_reason_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | RelationshipTraversalTruncatedReasonType0 | Unset, data)

        truncated_reason = _parse_truncated_reason(d.pop("truncated_reason", UNSET))

        relationship_traversal = cls(
            depth_reached=depth_reached,
            edges=edges,
            entities=entities,
            start_entity_ids=start_entity_ids,
            truncated=truncated,
            truncated_reason=truncated_reason,
        )

        relationship_traversal.additional_properties = d
        return relationship_traversal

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
