from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define

from ..types import UNSET, Unset

T = TypeVar("T", bound="ExternalAppUpdate")


@_attrs_define
class ExternalAppUpdate:
    """
    Attributes:
        allowed_origins (list[str] | None | Unset):
        evidence_document_ids (list[UUID] | None | Unset):
        name (None | str | Unset):
        source_project_ids (list[UUID] | None | Unset):
    """

    allowed_origins: list[str] | None | Unset = UNSET
    evidence_document_ids: list[UUID] | None | Unset = UNSET
    name: None | str | Unset = UNSET
    source_project_ids: list[UUID] | None | Unset = UNSET

    def to_dict(self) -> dict[str, Any]:
        allowed_origins: list[str] | None | Unset
        if isinstance(self.allowed_origins, Unset):
            allowed_origins = UNSET
        elif isinstance(self.allowed_origins, list):
            allowed_origins = self.allowed_origins

        else:
            allowed_origins = self.allowed_origins

        evidence_document_ids: list[str] | None | Unset
        if isinstance(self.evidence_document_ids, Unset):
            evidence_document_ids = UNSET
        elif isinstance(self.evidence_document_ids, list):
            evidence_document_ids = []
            for evidence_document_ids_type_0_item_data in self.evidence_document_ids:
                evidence_document_ids_type_0_item = str(evidence_document_ids_type_0_item_data)
                evidence_document_ids.append(evidence_document_ids_type_0_item)

        else:
            evidence_document_ids = self.evidence_document_ids

        name: None | str | Unset
        if isinstance(self.name, Unset):
            name = UNSET
        else:
            name = self.name

        source_project_ids: list[str] | None | Unset
        if isinstance(self.source_project_ids, Unset):
            source_project_ids = UNSET
        elif isinstance(self.source_project_ids, list):
            source_project_ids = []
            for source_project_ids_type_0_item_data in self.source_project_ids:
                source_project_ids_type_0_item = str(source_project_ids_type_0_item_data)
                source_project_ids.append(source_project_ids_type_0_item)

        else:
            source_project_ids = self.source_project_ids

        field_dict: dict[str, Any] = {}

        field_dict.update({})
        if allowed_origins is not UNSET:
            field_dict["allowed_origins"] = allowed_origins
        if evidence_document_ids is not UNSET:
            field_dict["evidence_document_ids"] = evidence_document_ids
        if name is not UNSET:
            field_dict["name"] = name
        if source_project_ids is not UNSET:
            field_dict["source_project_ids"] = source_project_ids

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)

        def _parse_allowed_origins(data: object) -> list[str] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                allowed_origins_type_0 = cast(list[str], data)

                return allowed_origins_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[str] | None | Unset, data)

        allowed_origins = _parse_allowed_origins(d.pop("allowed_origins", UNSET))

        def _parse_evidence_document_ids(data: object) -> list[UUID] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                evidence_document_ids_type_0 = []
                _evidence_document_ids_type_0 = data
                for evidence_document_ids_type_0_item_data in _evidence_document_ids_type_0:
                    evidence_document_ids_type_0_item = UUID(evidence_document_ids_type_0_item_data)

                    evidence_document_ids_type_0.append(evidence_document_ids_type_0_item)

                return evidence_document_ids_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[UUID] | None | Unset, data)

        evidence_document_ids = _parse_evidence_document_ids(d.pop("evidence_document_ids", UNSET))

        def _parse_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        name = _parse_name(d.pop("name", UNSET))

        def _parse_source_project_ids(data: object) -> list[UUID] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                source_project_ids_type_0 = []
                _source_project_ids_type_0 = data
                for source_project_ids_type_0_item_data in _source_project_ids_type_0:
                    source_project_ids_type_0_item = UUID(source_project_ids_type_0_item_data)

                    source_project_ids_type_0.append(source_project_ids_type_0_item)

                return source_project_ids_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[UUID] | None | Unset, data)

        source_project_ids = _parse_source_project_ids(d.pop("source_project_ids", UNSET))

        external_app_update = cls(
            allowed_origins=allowed_origins,
            evidence_document_ids=evidence_document_ids,
            name=name,
            source_project_ids=source_project_ids,
        )

        return external_app_update
