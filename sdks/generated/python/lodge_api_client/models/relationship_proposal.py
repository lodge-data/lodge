from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="RelationshipProposal")


@_attrs_define
class RelationshipProposal:
    """
    Attributes:
        id (UUID):
        confidence (float | None | Unset):
        created_at (None | str | Unset):
        decided_at (None | str | Unset):
        fact_kind (None | str | Unset):
        property_name (None | str | Unset):
        relationship_id (None | Unset | UUID):
        status (None | str | Unset):
        superseded_by_id (None | Unset | UUID):
        title (None | str | Unset):
    """

    id: UUID
    confidence: float | None | Unset = UNSET
    created_at: None | str | Unset = UNSET
    decided_at: None | str | Unset = UNSET
    fact_kind: None | str | Unset = UNSET
    property_name: None | str | Unset = UNSET
    relationship_id: None | Unset | UUID = UNSET
    status: None | str | Unset = UNSET
    superseded_by_id: None | Unset | UUID = UNSET
    title: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        id = str(self.id)

        confidence: float | None | Unset
        if isinstance(self.confidence, Unset):
            confidence = UNSET
        else:
            confidence = self.confidence

        created_at: None | str | Unset
        if isinstance(self.created_at, Unset):
            created_at = UNSET
        else:
            created_at = self.created_at

        decided_at: None | str | Unset
        if isinstance(self.decided_at, Unset):
            decided_at = UNSET
        else:
            decided_at = self.decided_at

        fact_kind: None | str | Unset
        if isinstance(self.fact_kind, Unset):
            fact_kind = UNSET
        else:
            fact_kind = self.fact_kind

        property_name: None | str | Unset
        if isinstance(self.property_name, Unset):
            property_name = UNSET
        else:
            property_name = self.property_name

        relationship_id: None | str | Unset
        if isinstance(self.relationship_id, Unset):
            relationship_id = UNSET
        elif isinstance(self.relationship_id, UUID):
            relationship_id = str(self.relationship_id)
        else:
            relationship_id = self.relationship_id

        status: None | str | Unset
        if isinstance(self.status, Unset):
            status = UNSET
        else:
            status = self.status

        superseded_by_id: None | str | Unset
        if isinstance(self.superseded_by_id, Unset):
            superseded_by_id = UNSET
        elif isinstance(self.superseded_by_id, UUID):
            superseded_by_id = str(self.superseded_by_id)
        else:
            superseded_by_id = self.superseded_by_id

        title: None | str | Unset
        if isinstance(self.title, Unset):
            title = UNSET
        else:
            title = self.title

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "id": id,
            }
        )
        if confidence is not UNSET:
            field_dict["confidence"] = confidence
        if created_at is not UNSET:
            field_dict["created_at"] = created_at
        if decided_at is not UNSET:
            field_dict["decided_at"] = decided_at
        if fact_kind is not UNSET:
            field_dict["fact_kind"] = fact_kind
        if property_name is not UNSET:
            field_dict["property_name"] = property_name
        if relationship_id is not UNSET:
            field_dict["relationship_id"] = relationship_id
        if status is not UNSET:
            field_dict["status"] = status
        if superseded_by_id is not UNSET:
            field_dict["superseded_by_id"] = superseded_by_id
        if title is not UNSET:
            field_dict["title"] = title

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        id = UUID(d.pop("id"))

        def _parse_confidence(data: object) -> float | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(float | None | Unset, data)

        confidence = _parse_confidence(d.pop("confidence", UNSET))

        def _parse_created_at(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        created_at = _parse_created_at(d.pop("created_at", UNSET))

        def _parse_decided_at(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        decided_at = _parse_decided_at(d.pop("decided_at", UNSET))

        def _parse_fact_kind(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        fact_kind = _parse_fact_kind(d.pop("fact_kind", UNSET))

        def _parse_property_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        property_name = _parse_property_name(d.pop("property_name", UNSET))

        def _parse_relationship_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                relationship_id_type_0 = UUID(data)

                return relationship_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        relationship_id = _parse_relationship_id(d.pop("relationship_id", UNSET))

        def _parse_status(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        status = _parse_status(d.pop("status", UNSET))

        def _parse_superseded_by_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                superseded_by_id_type_0 = UUID(data)

                return superseded_by_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        superseded_by_id = _parse_superseded_by_id(d.pop("superseded_by_id", UNSET))

        def _parse_title(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        title = _parse_title(d.pop("title", UNSET))

        relationship_proposal = cls(
            id=id,
            confidence=confidence,
            created_at=created_at,
            decided_at=decided_at,
            fact_kind=fact_kind,
            property_name=property_name,
            relationship_id=relationship_id,
            status=status,
            superseded_by_id=superseded_by_id,
            title=title,
        )

        relationship_proposal.additional_properties = d
        return relationship_proposal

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
