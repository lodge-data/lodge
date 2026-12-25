from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.entity_create_request_properties import EntityCreateRequestProperties
    from ..models.entity_identifier_input import EntityIdentifierInput


T = TypeVar("T", bound="EntityCreateRequest")


@_attrs_define
class EntityCreateRequest:
    """
    Attributes:
        canonical_name (str):
        entity_type (str):
        project_id (UUID):
        context_summary (str | Unset):  Default: ''.
        evidence_file_ids (list[UUID] | Unset):
        identifiers (list[EntityIdentifierInput] | Unset):
        properties (EntityCreateRequestProperties | Unset):
    """

    canonical_name: str
    entity_type: str
    project_id: UUID
    context_summary: str | Unset = ""
    evidence_file_ids: list[UUID] | Unset = UNSET
    identifiers: list[EntityIdentifierInput] | Unset = UNSET
    properties: EntityCreateRequestProperties | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        canonical_name = self.canonical_name

        entity_type = self.entity_type

        project_id = str(self.project_id)

        context_summary = self.context_summary

        evidence_file_ids: list[str] | Unset = UNSET
        if not isinstance(self.evidence_file_ids, Unset):
            evidence_file_ids = []
            for evidence_file_ids_item_data in self.evidence_file_ids:
                evidence_file_ids_item = str(evidence_file_ids_item_data)
                evidence_file_ids.append(evidence_file_ids_item)

        identifiers: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.identifiers, Unset):
            identifiers = []
            for identifiers_item_data in self.identifiers:
                identifiers_item = identifiers_item_data.to_dict()
                identifiers.append(identifiers_item)

        properties: dict[str, Any] | Unset = UNSET
        if not isinstance(self.properties, Unset):
            properties = self.properties.to_dict()

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "canonical_name": canonical_name,
                "entity_type": entity_type,
                "project_id": project_id,
            }
        )
        if context_summary is not UNSET:
            field_dict["context_summary"] = context_summary
        if evidence_file_ids is not UNSET:
            field_dict["evidence_file_ids"] = evidence_file_ids
        if identifiers is not UNSET:
            field_dict["identifiers"] = identifiers
        if properties is not UNSET:
            field_dict["properties"] = properties

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.entity_create_request_properties import EntityCreateRequestProperties  # noqa: PLC0415
        from ..models.entity_identifier_input import EntityIdentifierInput  # noqa: PLC0415

        d = dict(src_dict)
        canonical_name = d.pop("canonical_name")

        entity_type = d.pop("entity_type")

        project_id = UUID(d.pop("project_id"))

        context_summary = d.pop("context_summary", UNSET)

        _evidence_file_ids = d.pop("evidence_file_ids", UNSET)
        evidence_file_ids: list[UUID] | Unset = UNSET
        if _evidence_file_ids is not UNSET:
            evidence_file_ids = []
            for evidence_file_ids_item_data in _evidence_file_ids:
                evidence_file_ids_item = UUID(evidence_file_ids_item_data)

                evidence_file_ids.append(evidence_file_ids_item)

        _identifiers = d.pop("identifiers", UNSET)
        identifiers: list[EntityIdentifierInput] | Unset = UNSET
        if _identifiers is not UNSET:
            identifiers = []
            for identifiers_item_data in _identifiers:
                identifiers_item = EntityIdentifierInput.from_dict(identifiers_item_data)

                identifiers.append(identifiers_item)

        _properties = d.pop("properties", UNSET)
        properties: EntityCreateRequestProperties | Unset
        if isinstance(_properties, Unset):
            properties = UNSET
        else:
            properties = EntityCreateRequestProperties.from_dict(_properties)

        entity_create_request = cls(
            canonical_name=canonical_name,
            entity_type=entity_type,
            project_id=project_id,
            context_summary=context_summary,
            evidence_file_ids=evidence_file_ids,
            identifiers=identifiers,
            properties=properties,
        )

        entity_create_request.additional_properties = d
        return entity_create_request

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
