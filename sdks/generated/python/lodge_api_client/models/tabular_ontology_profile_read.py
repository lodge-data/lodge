from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.tabular_ontology_profile_read_candidate_keys_item import TabularOntologyProfileReadCandidateKeysItem
    from ..models.tabular_ontology_profile_read_candidate_relationships_item import (
        TabularOntologyProfileReadCandidateRelationshipsItem,
    )
    from ..models.tabular_ontology_profile_read_column_profiles_item import TabularOntologyProfileReadColumnProfilesItem
    from ..models.tabular_ontology_profile_read_glossary_matches_item import (
        TabularOntologyProfileReadGlossaryMatchesItem,
    )


T = TypeVar("T", bound="TabularOntologyProfileRead")


@_attrs_define
class TabularOntologyProfileRead:
    """
    Attributes:
        candidate_keys (list[TabularOntologyProfileReadCandidateKeysItem]):
        candidate_relationships (list[TabularOntologyProfileReadCandidateRelationshipsItem]):
        captured_at (datetime.datetime):
        column_profiles (list[TabularOntologyProfileReadColumnProfilesItem]):
        created_at (datetime.datetime):
        datatable_id (UUID):
        glossary_matches (list[TabularOntologyProfileReadGlossaryMatchesItem]):
        id (UUID):
        profile_fingerprint (str):
        project_id (UUID):
        row_count (int):
        schema_fingerprint (str):
        source_transaction_id (None | UUID):
        updated_at (datetime.datetime):
        warnings (list[str]):
    """

    candidate_keys: list[TabularOntologyProfileReadCandidateKeysItem]
    candidate_relationships: list[TabularOntologyProfileReadCandidateRelationshipsItem]
    captured_at: datetime.datetime
    column_profiles: list[TabularOntologyProfileReadColumnProfilesItem]
    created_at: datetime.datetime
    datatable_id: UUID
    glossary_matches: list[TabularOntologyProfileReadGlossaryMatchesItem]
    id: UUID
    profile_fingerprint: str
    project_id: UUID
    row_count: int
    schema_fingerprint: str
    source_transaction_id: None | UUID
    updated_at: datetime.datetime
    warnings: list[str]
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        candidate_keys = []
        for candidate_keys_item_data in self.candidate_keys:
            candidate_keys_item = candidate_keys_item_data.to_dict()
            candidate_keys.append(candidate_keys_item)

        candidate_relationships = []
        for candidate_relationships_item_data in self.candidate_relationships:
            candidate_relationships_item = candidate_relationships_item_data.to_dict()
            candidate_relationships.append(candidate_relationships_item)

        captured_at = self.captured_at.isoformat()

        column_profiles = []
        for column_profiles_item_data in self.column_profiles:
            column_profiles_item = column_profiles_item_data.to_dict()
            column_profiles.append(column_profiles_item)

        created_at = self.created_at.isoformat()

        datatable_id = str(self.datatable_id)

        glossary_matches = []
        for glossary_matches_item_data in self.glossary_matches:
            glossary_matches_item = glossary_matches_item_data.to_dict()
            glossary_matches.append(glossary_matches_item)

        id = str(self.id)

        profile_fingerprint = self.profile_fingerprint

        project_id = str(self.project_id)

        row_count = self.row_count

        schema_fingerprint = self.schema_fingerprint

        source_transaction_id: None | str
        if isinstance(self.source_transaction_id, UUID):
            source_transaction_id = str(self.source_transaction_id)
        else:
            source_transaction_id = self.source_transaction_id

        updated_at = self.updated_at.isoformat()

        warnings = self.warnings

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "candidate_keys": candidate_keys,
                "candidate_relationships": candidate_relationships,
                "captured_at": captured_at,
                "column_profiles": column_profiles,
                "created_at": created_at,
                "datatable_id": datatable_id,
                "glossary_matches": glossary_matches,
                "id": id,
                "profile_fingerprint": profile_fingerprint,
                "project_id": project_id,
                "row_count": row_count,
                "schema_fingerprint": schema_fingerprint,
                "source_transaction_id": source_transaction_id,
                "updated_at": updated_at,
                "warnings": warnings,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.tabular_ontology_profile_read_candidate_keys_item import (
            TabularOntologyProfileReadCandidateKeysItem,  # noqa: PLC0415
        )
        from ..models.tabular_ontology_profile_read_candidate_relationships_item import (
            TabularOntologyProfileReadCandidateRelationshipsItem,  # noqa: PLC0415
        )
        from ..models.tabular_ontology_profile_read_column_profiles_item import (
            TabularOntologyProfileReadColumnProfilesItem,  # noqa: PLC0415
        )
        from ..models.tabular_ontology_profile_read_glossary_matches_item import (
            TabularOntologyProfileReadGlossaryMatchesItem,  # noqa: PLC0415
        )

        d = dict(src_dict)
        candidate_keys = []
        _candidate_keys = d.pop("candidate_keys")
        for candidate_keys_item_data in _candidate_keys:
            candidate_keys_item = TabularOntologyProfileReadCandidateKeysItem.from_dict(candidate_keys_item_data)

            candidate_keys.append(candidate_keys_item)

        candidate_relationships = []
        _candidate_relationships = d.pop("candidate_relationships")
        for candidate_relationships_item_data in _candidate_relationships:
            candidate_relationships_item = TabularOntologyProfileReadCandidateRelationshipsItem.from_dict(
                candidate_relationships_item_data
            )

            candidate_relationships.append(candidate_relationships_item)

        captured_at = datetime.datetime.fromisoformat(d.pop("captured_at"))

        column_profiles = []
        _column_profiles = d.pop("column_profiles")
        for column_profiles_item_data in _column_profiles:
            column_profiles_item = TabularOntologyProfileReadColumnProfilesItem.from_dict(column_profiles_item_data)

            column_profiles.append(column_profiles_item)

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        datatable_id = UUID(d.pop("datatable_id"))

        glossary_matches = []
        _glossary_matches = d.pop("glossary_matches")
        for glossary_matches_item_data in _glossary_matches:
            glossary_matches_item = TabularOntologyProfileReadGlossaryMatchesItem.from_dict(glossary_matches_item_data)

            glossary_matches.append(glossary_matches_item)

        id = UUID(d.pop("id"))

        profile_fingerprint = d.pop("profile_fingerprint")

        project_id = UUID(d.pop("project_id"))

        row_count = d.pop("row_count")

        schema_fingerprint = d.pop("schema_fingerprint")

        def _parse_source_transaction_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                source_transaction_id_type_0 = UUID(data)

                return source_transaction_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        source_transaction_id = _parse_source_transaction_id(d.pop("source_transaction_id"))

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        warnings = cast(list[str], d.pop("warnings"))

        tabular_ontology_profile_read = cls(
            candidate_keys=candidate_keys,
            candidate_relationships=candidate_relationships,
            captured_at=captured_at,
            column_profiles=column_profiles,
            created_at=created_at,
            datatable_id=datatable_id,
            glossary_matches=glossary_matches,
            id=id,
            profile_fingerprint=profile_fingerprint,
            project_id=project_id,
            row_count=row_count,
            schema_fingerprint=schema_fingerprint,
            source_transaction_id=source_transaction_id,
            updated_at=updated_at,
            warnings=warnings,
        )

        tabular_ontology_profile_read.additional_properties = d
        return tabular_ontology_profile_read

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
