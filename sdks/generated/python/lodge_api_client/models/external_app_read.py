from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.public_app_access_read import PublicAppAccessRead
    from ..models.public_app_evidence_document_read import PublicAppEvidenceDocumentRead
    from ..models.public_app_source_read import PublicAppSourceRead


T = TypeVar("T", bound="ExternalAppRead")


@_attrs_define
class ExternalAppRead:
    """
    Attributes:
        access (PublicAppAccessRead):
        allowed_origins (list[str]):
        app_id (str):
        created_at (datetime.datetime):
        id (UUID):
        name (str):
        evidence_documents (list[PublicAppEvidenceDocumentRead] | Unset):
        sources (list[PublicAppSourceRead] | Unset):
    """

    access: PublicAppAccessRead
    allowed_origins: list[str]
    app_id: str
    created_at: datetime.datetime
    id: UUID
    name: str
    evidence_documents: list[PublicAppEvidenceDocumentRead] | Unset = UNSET
    sources: list[PublicAppSourceRead] | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        access = self.access.to_dict()

        allowed_origins = self.allowed_origins

        app_id = self.app_id

        created_at = self.created_at.isoformat()

        id = str(self.id)

        name = self.name

        evidence_documents: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.evidence_documents, Unset):
            evidence_documents = []
            for evidence_documents_item_data in self.evidence_documents:
                evidence_documents_item = evidence_documents_item_data.to_dict()
                evidence_documents.append(evidence_documents_item)

        sources: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.sources, Unset):
            sources = []
            for sources_item_data in self.sources:
                sources_item = sources_item_data.to_dict()
                sources.append(sources_item)

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "access": access,
                "allowed_origins": allowed_origins,
                "app_id": app_id,
                "created_at": created_at,
                "id": id,
                "name": name,
            }
        )
        if evidence_documents is not UNSET:
            field_dict["evidence_documents"] = evidence_documents
        if sources is not UNSET:
            field_dict["sources"] = sources

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.public_app_access_read import PublicAppAccessRead  # noqa: PLC0415
        from ..models.public_app_evidence_document_read import PublicAppEvidenceDocumentRead  # noqa: PLC0415
        from ..models.public_app_source_read import PublicAppSourceRead  # noqa: PLC0415

        d = dict(src_dict)
        access = PublicAppAccessRead.from_dict(d.pop("access"))

        allowed_origins = cast(list[str], d.pop("allowed_origins"))

        app_id = d.pop("app_id")

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        id = UUID(d.pop("id"))

        name = d.pop("name")

        _evidence_documents = d.pop("evidence_documents", UNSET)
        evidence_documents: list[PublicAppEvidenceDocumentRead] | Unset = UNSET
        if _evidence_documents is not UNSET:
            evidence_documents = []
            for evidence_documents_item_data in _evidence_documents:
                evidence_documents_item = PublicAppEvidenceDocumentRead.from_dict(evidence_documents_item_data)

                evidence_documents.append(evidence_documents_item)

        _sources = d.pop("sources", UNSET)
        sources: list[PublicAppSourceRead] | Unset = UNSET
        if _sources is not UNSET:
            sources = []
            for sources_item_data in _sources:
                sources_item = PublicAppSourceRead.from_dict(sources_item_data)

                sources.append(sources_item)

        external_app_read = cls(
            access=access,
            allowed_origins=allowed_origins,
            app_id=app_id,
            created_at=created_at,
            id=id,
            name=name,
            evidence_documents=evidence_documents,
            sources=sources,
        )

        external_app_read.additional_properties = d
        return external_app_read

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
