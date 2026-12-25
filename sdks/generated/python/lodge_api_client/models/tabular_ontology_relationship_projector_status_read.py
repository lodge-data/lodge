from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.tabular_ontology_relationship_projector_status_read_graph_diff_summary import (
        TabularOntologyRelationshipProjectorStatusReadGraphDiffSummary,
    )


T = TypeVar("T", bound="TabularOntologyRelationshipProjectorStatusRead")


@_attrs_define
class TabularOntologyRelationshipProjectorStatusRead:
    """Computed readiness for one deterministic relationship projector.

    Attributes:
        graph_diff_summary (TabularOntologyRelationshipProjectorStatusReadGraphDiffSummary):
        preview_relationship_count (int | None):
        preview_relationship_count_is_upper_bound (bool):
        projection_stage (str):
        projector_id (str):
        projector_key (str):
        projector_label (str):
        relationship_type (str):
        source_columns (list[str]):
        stale_cleanup_scope (str):
        target_entity_type (None | str):
        target_identity_columns (list[str]):
        target_mapping_id (None | UUID):
        current_target_mapping_id (None | Unset | UUID):
        source_record_entity_type (None | str | Unset):
        source_record_project_id (None | Unset | UUID):
        target_identifier_namespace (None | str | Unset):
        target_project_id (None | Unset | UUID):
    """

    graph_diff_summary: TabularOntologyRelationshipProjectorStatusReadGraphDiffSummary
    preview_relationship_count: int | None
    preview_relationship_count_is_upper_bound: bool
    projection_stage: str
    projector_id: str
    projector_key: str
    projector_label: str
    relationship_type: str
    source_columns: list[str]
    stale_cleanup_scope: str
    target_entity_type: None | str
    target_identity_columns: list[str]
    target_mapping_id: None | UUID
    current_target_mapping_id: None | Unset | UUID = UNSET
    source_record_entity_type: None | str | Unset = UNSET
    source_record_project_id: None | Unset | UUID = UNSET
    target_identifier_namespace: None | str | Unset = UNSET
    target_project_id: None | Unset | UUID = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        graph_diff_summary = self.graph_diff_summary.to_dict()

        preview_relationship_count: int | None
        preview_relationship_count = self.preview_relationship_count

        preview_relationship_count_is_upper_bound = self.preview_relationship_count_is_upper_bound

        projection_stage = self.projection_stage

        projector_id = self.projector_id

        projector_key = self.projector_key

        projector_label = self.projector_label

        relationship_type = self.relationship_type

        source_columns = self.source_columns

        stale_cleanup_scope = self.stale_cleanup_scope

        target_entity_type: None | str
        target_entity_type = self.target_entity_type

        target_identity_columns = self.target_identity_columns

        target_mapping_id: None | str
        if isinstance(self.target_mapping_id, UUID):
            target_mapping_id = str(self.target_mapping_id)
        else:
            target_mapping_id = self.target_mapping_id

        current_target_mapping_id: None | str | Unset
        if isinstance(self.current_target_mapping_id, Unset):
            current_target_mapping_id = UNSET
        elif isinstance(self.current_target_mapping_id, UUID):
            current_target_mapping_id = str(self.current_target_mapping_id)
        else:
            current_target_mapping_id = self.current_target_mapping_id

        source_record_entity_type: None | str | Unset
        if isinstance(self.source_record_entity_type, Unset):
            source_record_entity_type = UNSET
        else:
            source_record_entity_type = self.source_record_entity_type

        source_record_project_id: None | str | Unset
        if isinstance(self.source_record_project_id, Unset):
            source_record_project_id = UNSET
        elif isinstance(self.source_record_project_id, UUID):
            source_record_project_id = str(self.source_record_project_id)
        else:
            source_record_project_id = self.source_record_project_id

        target_identifier_namespace: None | str | Unset
        if isinstance(self.target_identifier_namespace, Unset):
            target_identifier_namespace = UNSET
        else:
            target_identifier_namespace = self.target_identifier_namespace

        target_project_id: None | str | Unset
        if isinstance(self.target_project_id, Unset):
            target_project_id = UNSET
        elif isinstance(self.target_project_id, UUID):
            target_project_id = str(self.target_project_id)
        else:
            target_project_id = self.target_project_id

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "graph_diff_summary": graph_diff_summary,
                "preview_relationship_count": preview_relationship_count,
                "preview_relationship_count_is_upper_bound": preview_relationship_count_is_upper_bound,
                "projection_stage": projection_stage,
                "projector_id": projector_id,
                "projector_key": projector_key,
                "projector_label": projector_label,
                "relationship_type": relationship_type,
                "source_columns": source_columns,
                "stale_cleanup_scope": stale_cleanup_scope,
                "target_entity_type": target_entity_type,
                "target_identity_columns": target_identity_columns,
                "target_mapping_id": target_mapping_id,
            }
        )
        if current_target_mapping_id is not UNSET:
            field_dict["current_target_mapping_id"] = current_target_mapping_id
        if source_record_entity_type is not UNSET:
            field_dict["source_record_entity_type"] = source_record_entity_type
        if source_record_project_id is not UNSET:
            field_dict["source_record_project_id"] = source_record_project_id
        if target_identifier_namespace is not UNSET:
            field_dict["target_identifier_namespace"] = target_identifier_namespace
        if target_project_id is not UNSET:
            field_dict["target_project_id"] = target_project_id

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.tabular_ontology_relationship_projector_status_read_graph_diff_summary import (
            TabularOntologyRelationshipProjectorStatusReadGraphDiffSummary,  # noqa: PLC0415
        )

        d = dict(src_dict)
        graph_diff_summary = TabularOntologyRelationshipProjectorStatusReadGraphDiffSummary.from_dict(
            d.pop("graph_diff_summary")
        )

        def _parse_preview_relationship_count(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        preview_relationship_count = _parse_preview_relationship_count(d.pop("preview_relationship_count"))

        preview_relationship_count_is_upper_bound = d.pop("preview_relationship_count_is_upper_bound")

        projection_stage = d.pop("projection_stage")

        projector_id = d.pop("projector_id")

        projector_key = d.pop("projector_key")

        projector_label = d.pop("projector_label")

        relationship_type = d.pop("relationship_type")

        source_columns = cast(list[str], d.pop("source_columns"))

        stale_cleanup_scope = d.pop("stale_cleanup_scope")

        def _parse_target_entity_type(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        target_entity_type = _parse_target_entity_type(d.pop("target_entity_type"))

        target_identity_columns = cast(list[str], d.pop("target_identity_columns"))

        def _parse_target_mapping_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                target_mapping_id_type_0 = UUID(data)

                return target_mapping_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        target_mapping_id = _parse_target_mapping_id(d.pop("target_mapping_id"))

        def _parse_current_target_mapping_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                current_target_mapping_id_type_0 = UUID(data)

                return current_target_mapping_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        current_target_mapping_id = _parse_current_target_mapping_id(d.pop("current_target_mapping_id", UNSET))

        def _parse_source_record_entity_type(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        source_record_entity_type = _parse_source_record_entity_type(d.pop("source_record_entity_type", UNSET))

        def _parse_source_record_project_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                source_record_project_id_type_0 = UUID(data)

                return source_record_project_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        source_record_project_id = _parse_source_record_project_id(d.pop("source_record_project_id", UNSET))

        def _parse_target_identifier_namespace(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        target_identifier_namespace = _parse_target_identifier_namespace(d.pop("target_identifier_namespace", UNSET))

        def _parse_target_project_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                target_project_id_type_0 = UUID(data)

                return target_project_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        target_project_id = _parse_target_project_id(d.pop("target_project_id", UNSET))

        tabular_ontology_relationship_projector_status_read = cls(
            graph_diff_summary=graph_diff_summary,
            preview_relationship_count=preview_relationship_count,
            preview_relationship_count_is_upper_bound=preview_relationship_count_is_upper_bound,
            projection_stage=projection_stage,
            projector_id=projector_id,
            projector_key=projector_key,
            projector_label=projector_label,
            relationship_type=relationship_type,
            source_columns=source_columns,
            stale_cleanup_scope=stale_cleanup_scope,
            target_entity_type=target_entity_type,
            target_identity_columns=target_identity_columns,
            target_mapping_id=target_mapping_id,
            current_target_mapping_id=current_target_mapping_id,
            source_record_entity_type=source_record_entity_type,
            source_record_project_id=source_record_project_id,
            target_identifier_namespace=target_identifier_namespace,
            target_project_id=target_project_id,
        )

        tabular_ontology_relationship_projector_status_read.additional_properties = d
        return tabular_ontology_relationship_projector_status_read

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
