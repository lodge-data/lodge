from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.public_app_access_update import PublicAppAccessUpdate


T = TypeVar("T", bound="ExternalAppCreate")


@_attrs_define
class ExternalAppCreate:
    """
    Attributes:
        access (PublicAppAccessUpdate):
        name (str):
        allowed_origins (list[str] | Unset):
        evidence_document_ids (list[UUID] | Unset):
        source_project_ids (list[UUID] | Unset):
    """

    access: PublicAppAccessUpdate
    name: str
    allowed_origins: list[str] | Unset = UNSET
    evidence_document_ids: list[UUID] | Unset = UNSET
    source_project_ids: list[UUID] | Unset = UNSET

    def to_dict(self) -> dict[str, Any]:
        access = self.access.to_dict()

        name = self.name

        allowed_origins: list[str] | Unset = UNSET
        if not isinstance(self.allowed_origins, Unset):
            allowed_origins = self.allowed_origins

        evidence_document_ids: list[str] | Unset = UNSET
        if not isinstance(self.evidence_document_ids, Unset):
            evidence_document_ids = []
            for evidence_document_ids_item_data in self.evidence_document_ids:
                evidence_document_ids_item = str(evidence_document_ids_item_data)
                evidence_document_ids.append(evidence_document_ids_item)

        source_project_ids: list[str] | Unset = UNSET
        if not isinstance(self.source_project_ids, Unset):
            source_project_ids = []
            for source_project_ids_item_data in self.source_project_ids:
                source_project_ids_item = str(source_project_ids_item_data)
                source_project_ids.append(source_project_ids_item)

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "access": access,
                "name": name,
            }
        )
        if allowed_origins is not UNSET:
            field_dict["allowed_origins"] = allowed_origins
        if evidence_document_ids is not UNSET:
            field_dict["evidence_document_ids"] = evidence_document_ids
        if source_project_ids is not UNSET:
            field_dict["source_project_ids"] = source_project_ids

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.public_app_access_update import PublicAppAccessUpdate  # noqa: PLC0415

        d = dict(src_dict)
        access = PublicAppAccessUpdate.from_dict(d.pop("access"))

        name = d.pop("name")

        allowed_origins = cast(list[str], d.pop("allowed_origins", UNSET))

        _evidence_document_ids = d.pop("evidence_document_ids", UNSET)
        evidence_document_ids: list[UUID] | Unset = UNSET
        if _evidence_document_ids is not UNSET:
            evidence_document_ids = []
            for evidence_document_ids_item_data in _evidence_document_ids:
                evidence_document_ids_item = UUID(evidence_document_ids_item_data)

                evidence_document_ids.append(evidence_document_ids_item)

        _source_project_ids = d.pop("source_project_ids", UNSET)
        source_project_ids: list[UUID] | Unset = UNSET
        if _source_project_ids is not UNSET:
            source_project_ids = []
            for source_project_ids_item_data in _source_project_ids:
                source_project_ids_item = UUID(source_project_ids_item_data)

                source_project_ids.append(source_project_ids_item)

        external_app_create = cls(
            access=access,
            name=name,
            allowed_origins=allowed_origins,
            evidence_document_ids=evidence_document_ids,
            source_project_ids=source_project_ids,
        )

        return external_app_create
