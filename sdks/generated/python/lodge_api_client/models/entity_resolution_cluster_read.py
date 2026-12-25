from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.entity_resolution_cluster_read_action_counts import EntityResolutionClusterReadActionCounts


T = TypeVar("T", bound="EntityResolutionClusterRead")


@_attrs_define
class EntityResolutionClusterRead:
    """
    Attributes:
        action_counts (EntityResolutionClusterReadActionCounts):
        canonical_entity_id (UUID):
        cluster_key (str):
        max_score (float):
        member_entity_ids (list[UUID]):
        min_score (float):
    """

    action_counts: EntityResolutionClusterReadActionCounts
    canonical_entity_id: UUID
    cluster_key: str
    max_score: float
    member_entity_ids: list[UUID]
    min_score: float
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        action_counts = self.action_counts.to_dict()

        canonical_entity_id = str(self.canonical_entity_id)

        cluster_key = self.cluster_key

        max_score = self.max_score

        member_entity_ids = []
        for member_entity_ids_item_data in self.member_entity_ids:
            member_entity_ids_item = str(member_entity_ids_item_data)
            member_entity_ids.append(member_entity_ids_item)

        min_score = self.min_score

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "action_counts": action_counts,
                "canonical_entity_id": canonical_entity_id,
                "cluster_key": cluster_key,
                "max_score": max_score,
                "member_entity_ids": member_entity_ids,
                "min_score": min_score,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.entity_resolution_cluster_read_action_counts import EntityResolutionClusterReadActionCounts  # noqa: PLC0415

        d = dict(src_dict)
        action_counts = EntityResolutionClusterReadActionCounts.from_dict(d.pop("action_counts"))

        canonical_entity_id = UUID(d.pop("canonical_entity_id"))

        cluster_key = d.pop("cluster_key")

        max_score = d.pop("max_score")

        member_entity_ids = []
        _member_entity_ids = d.pop("member_entity_ids")
        for member_entity_ids_item_data in _member_entity_ids:
            member_entity_ids_item = UUID(member_entity_ids_item_data)

            member_entity_ids.append(member_entity_ids_item)

        min_score = d.pop("min_score")

        entity_resolution_cluster_read = cls(
            action_counts=action_counts,
            canonical_entity_id=canonical_entity_id,
            cluster_key=cluster_key,
            max_score=max_score,
            member_entity_ids=member_entity_ids,
            min_score=min_score,
        )

        entity_resolution_cluster_read.additional_properties = d
        return entity_resolution_cluster_read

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
