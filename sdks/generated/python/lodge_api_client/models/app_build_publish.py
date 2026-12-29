from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define

from ..types import UNSET, Unset

T = TypeVar("T", bound="AppBuildPublish")


@_attrs_define
class AppBuildPublish:
    """The same selection as a bundle publish; the bundle is the build's own.

    Attributes:
        evidence_document_ids (list[UUID] | None | Unset): The documents the app releases to its viewers as evidence, as
            the complete list. Omitted, they are left as they are. Each must be a document the publisher reads in a project
            the app reads.
        source_project_ids (list[UUID] | None | Unset): The other projects the app reads, as the complete list. Omitted,
            they are left as they are. Each must be a project the publisher reads and stays pending until its owners approve
            it.
        subdomain_slug (None | str | Unset): Optional self-serve subdomain label under the deployment's app subdomain
            base (for example 'basketball' for basketball.lodge.ac) to claim atomically on publish.
    """

    evidence_document_ids: list[UUID] | None | Unset = UNSET
    source_project_ids: list[UUID] | None | Unset = UNSET
    subdomain_slug: None | str | Unset = UNSET

    def to_dict(self) -> dict[str, Any]:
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

        subdomain_slug: None | str | Unset
        if isinstance(self.subdomain_slug, Unset):
            subdomain_slug = UNSET
        else:
            subdomain_slug = self.subdomain_slug

        field_dict: dict[str, Any] = {}

        field_dict.update({})
        if evidence_document_ids is not UNSET:
            field_dict["evidence_document_ids"] = evidence_document_ids
        if source_project_ids is not UNSET:
            field_dict["source_project_ids"] = source_project_ids
        if subdomain_slug is not UNSET:
            field_dict["subdomain_slug"] = subdomain_slug

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)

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

        def _parse_subdomain_slug(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        subdomain_slug = _parse_subdomain_slug(d.pop("subdomain_slug", UNSET))

        app_build_publish = cls(
            evidence_document_ids=evidence_document_ids,
            source_project_ids=source_project_ids,
            subdomain_slug=subdomain_slug,
        )

        return app_build_publish
