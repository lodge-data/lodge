from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.relationship_evidence_item_evidence_locator_type_0 import RelationshipEvidenceItemEvidenceLocatorType0
    from ..models.relationship_evidence_item_output_locator_type_0 import RelationshipEvidenceItemOutputLocatorType0
    from ..models.relationship_evidence_source import RelationshipEvidenceSource


T = TypeVar("T", bound="RelationshipEvidenceItem")


@_attrs_define
class RelationshipEvidenceItem:
    """
    Attributes:
        id (UUID):
        source (RelationshipEvidenceSource):
        confidence (float | None | Unset):
        created_at (None | str | Unset):
        evidence_locator (None | RelationshipEvidenceItemEvidenceLocatorType0 | Unset):
        evidence_summary (None | str | Unset):
        output_locator (None | RelationshipEvidenceItemOutputLocatorType0 | Unset):
        projector_id (None | str | Unset):
        review_status (None | str | Unset):
        status (None | str | Unset):
        updated_at (None | str | Unset):
        write_scope (None | str | Unset):
    """

    id: UUID
    source: RelationshipEvidenceSource
    confidence: float | None | Unset = UNSET
    created_at: None | str | Unset = UNSET
    evidence_locator: None | RelationshipEvidenceItemEvidenceLocatorType0 | Unset = UNSET
    evidence_summary: None | str | Unset = UNSET
    output_locator: None | RelationshipEvidenceItemOutputLocatorType0 | Unset = UNSET
    projector_id: None | str | Unset = UNSET
    review_status: None | str | Unset = UNSET
    status: None | str | Unset = UNSET
    updated_at: None | str | Unset = UNSET
    write_scope: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.relationship_evidence_item_evidence_locator_type_0 import (
            RelationshipEvidenceItemEvidenceLocatorType0,  # noqa: PLC0415
        )
        from ..models.relationship_evidence_item_output_locator_type_0 import RelationshipEvidenceItemOutputLocatorType0  # noqa: PLC0415

        id = str(self.id)

        source = self.source.to_dict()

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

        evidence_locator: dict[str, Any] | None | Unset
        if isinstance(self.evidence_locator, Unset):
            evidence_locator = UNSET
        elif isinstance(self.evidence_locator, RelationshipEvidenceItemEvidenceLocatorType0):
            evidence_locator = self.evidence_locator.to_dict()
        else:
            evidence_locator = self.evidence_locator

        evidence_summary: None | str | Unset
        if isinstance(self.evidence_summary, Unset):
            evidence_summary = UNSET
        else:
            evidence_summary = self.evidence_summary

        output_locator: dict[str, Any] | None | Unset
        if isinstance(self.output_locator, Unset):
            output_locator = UNSET
        elif isinstance(self.output_locator, RelationshipEvidenceItemOutputLocatorType0):
            output_locator = self.output_locator.to_dict()
        else:
            output_locator = self.output_locator

        projector_id: None | str | Unset
        if isinstance(self.projector_id, Unset):
            projector_id = UNSET
        else:
            projector_id = self.projector_id

        review_status: None | str | Unset
        if isinstance(self.review_status, Unset):
            review_status = UNSET
        else:
            review_status = self.review_status

        status: None | str | Unset
        if isinstance(self.status, Unset):
            status = UNSET
        else:
            status = self.status

        updated_at: None | str | Unset
        if isinstance(self.updated_at, Unset):
            updated_at = UNSET
        else:
            updated_at = self.updated_at

        write_scope: None | str | Unset
        if isinstance(self.write_scope, Unset):
            write_scope = UNSET
        else:
            write_scope = self.write_scope

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "id": id,
                "source": source,
            }
        )
        if confidence is not UNSET:
            field_dict["confidence"] = confidence
        if created_at is not UNSET:
            field_dict["created_at"] = created_at
        if evidence_locator is not UNSET:
            field_dict["evidence_locator"] = evidence_locator
        if evidence_summary is not UNSET:
            field_dict["evidence_summary"] = evidence_summary
        if output_locator is not UNSET:
            field_dict["output_locator"] = output_locator
        if projector_id is not UNSET:
            field_dict["projector_id"] = projector_id
        if review_status is not UNSET:
            field_dict["review_status"] = review_status
        if status is not UNSET:
            field_dict["status"] = status
        if updated_at is not UNSET:
            field_dict["updated_at"] = updated_at
        if write_scope is not UNSET:
            field_dict["write_scope"] = write_scope

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.relationship_evidence_item_evidence_locator_type_0 import (
            RelationshipEvidenceItemEvidenceLocatorType0,  # noqa: PLC0415
        )
        from ..models.relationship_evidence_item_output_locator_type_0 import RelationshipEvidenceItemOutputLocatorType0  # noqa: PLC0415
        from ..models.relationship_evidence_source import RelationshipEvidenceSource  # noqa: PLC0415

        d = dict(src_dict)
        id = UUID(d.pop("id"))

        source = RelationshipEvidenceSource.from_dict(d.pop("source"))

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

        def _parse_evidence_locator(data: object) -> None | RelationshipEvidenceItemEvidenceLocatorType0 | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                evidence_locator_type_0 = RelationshipEvidenceItemEvidenceLocatorType0.from_dict(data)

                return evidence_locator_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | RelationshipEvidenceItemEvidenceLocatorType0 | Unset, data)

        evidence_locator = _parse_evidence_locator(d.pop("evidence_locator", UNSET))

        def _parse_evidence_summary(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        evidence_summary = _parse_evidence_summary(d.pop("evidence_summary", UNSET))

        def _parse_output_locator(data: object) -> None | RelationshipEvidenceItemOutputLocatorType0 | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                output_locator_type_0 = RelationshipEvidenceItemOutputLocatorType0.from_dict(data)

                return output_locator_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | RelationshipEvidenceItemOutputLocatorType0 | Unset, data)

        output_locator = _parse_output_locator(d.pop("output_locator", UNSET))

        def _parse_projector_id(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        projector_id = _parse_projector_id(d.pop("projector_id", UNSET))

        def _parse_review_status(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        review_status = _parse_review_status(d.pop("review_status", UNSET))

        def _parse_status(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        status = _parse_status(d.pop("status", UNSET))

        def _parse_updated_at(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        updated_at = _parse_updated_at(d.pop("updated_at", UNSET))

        def _parse_write_scope(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        write_scope = _parse_write_scope(d.pop("write_scope", UNSET))

        relationship_evidence_item = cls(
            id=id,
            source=source,
            confidence=confidence,
            created_at=created_at,
            evidence_locator=evidence_locator,
            evidence_summary=evidence_summary,
            output_locator=output_locator,
            projector_id=projector_id,
            review_status=review_status,
            status=status,
            updated_at=updated_at,
            write_scope=write_scope,
        )

        relationship_evidence_item.additional_properties = d
        return relationship_evidence_item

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
