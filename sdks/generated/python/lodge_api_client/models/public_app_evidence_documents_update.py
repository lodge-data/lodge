from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define

T = TypeVar("T", bound="PublicAppEvidenceDocumentsUpdate")


@_attrs_define
class PublicAppEvidenceDocumentsUpdate:
    """The complete list of evidence documents. A document left out is withdrawn.

    Attributes:
        evidence_document_ids (list[UUID]):
    """

    evidence_document_ids: list[UUID]

    def to_dict(self) -> dict[str, Any]:
        evidence_document_ids = []
        for evidence_document_ids_item_data in self.evidence_document_ids:
            evidence_document_ids_item = str(evidence_document_ids_item_data)
            evidence_document_ids.append(evidence_document_ids_item)

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "evidence_document_ids": evidence_document_ids,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        evidence_document_ids = []
        _evidence_document_ids = d.pop("evidence_document_ids")
        for evidence_document_ids_item_data in _evidence_document_ids:
            evidence_document_ids_item = UUID(evidence_document_ids_item_data)

            evidence_document_ids.append(evidence_document_ids_item)

        public_app_evidence_documents_update = cls(
            evidence_document_ids=evidence_document_ids,
        )

        return public_app_evidence_documents_update
