from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.document_citation_read import DocumentCitationRead
    from ..models.entity_property_evidence_recorded_stored import EntityPropertyEvidenceRecordedStored


T = TypeVar("T", bound="EntityPropertyEvidenceRecorded")


@_attrs_define
class EntityPropertyEvidenceRecorded:
    """
    Attributes:
        citation (DocumentCitationRead):
        entity_id (UUID):
        property_name (str):
        stored (EntityPropertyEvidenceRecordedStored): Where the value landed: a flat property or dated observations.
    """

    citation: DocumentCitationRead
    entity_id: UUID
    property_name: str
    stored: EntityPropertyEvidenceRecordedStored
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        citation = self.citation.to_dict()

        entity_id = str(self.entity_id)

        property_name = self.property_name

        stored = self.stored.to_dict()

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "citation": citation,
                "entity_id": entity_id,
                "property_name": property_name,
                "stored": stored,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.document_citation_read import DocumentCitationRead  # noqa: PLC0415
        from ..models.entity_property_evidence_recorded_stored import EntityPropertyEvidenceRecordedStored  # noqa: PLC0415

        d = dict(src_dict)
        citation = DocumentCitationRead.from_dict(d.pop("citation"))

        entity_id = UUID(d.pop("entity_id"))

        property_name = d.pop("property_name")

        stored = EntityPropertyEvidenceRecordedStored.from_dict(d.pop("stored"))

        entity_property_evidence_recorded = cls(
            citation=citation,
            entity_id=entity_id,
            property_name=property_name,
            stored=stored,
        )

        entity_property_evidence_recorded.additional_properties = d
        return entity_property_evidence_recorded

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
