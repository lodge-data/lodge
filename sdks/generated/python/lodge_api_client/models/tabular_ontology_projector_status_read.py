from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.tabular_ontology_projector_last_run_read import TabularOntologyProjectorLastRunRead
    from ..models.tabular_ontology_relationship_projector_status_read import (
        TabularOntologyRelationshipProjectorStatusRead,
    )


T = TypeVar("T", bound="TabularOntologyProjectorStatusRead")


@_attrs_define
class TabularOntologyProjectorStatusRead:
    """Computed readiness for the registered tabular entity projector.

    Attributes:
        aggregation (str):
        checkpoint_asset_keys (list[str]):
        dispatches_on_event (bool):
        graph_eligible (bool):
        graph_eligible_reason (str):
        identity_columns (list[str]):
        missing_required_fields (list[str]):
        policy_id (str):
        policy_mode (str):
        preview_entity_count (int | None):
        preview_entity_count_is_upper_bound (bool):
        projection_stage (str):
        projector_id (str):
        projector_key (str):
        projector_label (str):
        relationship_mapping_count (int):
        schema_current (bool):
        source_asset_id (UUID):
        source_asset_kind (str):
        source_materialization_id (None | UUID):
        stage_order (list[str]):
        validation_errors (list[str]):
        last_run (None | TabularOntologyProjectorLastRunRead | Unset):
        relationship_projectors (list[TabularOntologyRelationshipProjectorStatusRead] | Unset):
    """

    aggregation: str
    checkpoint_asset_keys: list[str]
    dispatches_on_event: bool
    graph_eligible: bool
    graph_eligible_reason: str
    identity_columns: list[str]
    missing_required_fields: list[str]
    policy_id: str
    policy_mode: str
    preview_entity_count: int | None
    preview_entity_count_is_upper_bound: bool
    projection_stage: str
    projector_id: str
    projector_key: str
    projector_label: str
    relationship_mapping_count: int
    schema_current: bool
    source_asset_id: UUID
    source_asset_kind: str
    source_materialization_id: None | UUID
    stage_order: list[str]
    validation_errors: list[str]
    last_run: None | TabularOntologyProjectorLastRunRead | Unset = UNSET
    relationship_projectors: list[TabularOntologyRelationshipProjectorStatusRead] | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.tabular_ontology_projector_last_run_read import TabularOntologyProjectorLastRunRead  # noqa: PLC0415

        aggregation = self.aggregation

        checkpoint_asset_keys = self.checkpoint_asset_keys

        dispatches_on_event = self.dispatches_on_event

        graph_eligible = self.graph_eligible

        graph_eligible_reason = self.graph_eligible_reason

        identity_columns = self.identity_columns

        missing_required_fields = self.missing_required_fields

        policy_id = self.policy_id

        policy_mode = self.policy_mode

        preview_entity_count: int | None
        preview_entity_count = self.preview_entity_count

        preview_entity_count_is_upper_bound = self.preview_entity_count_is_upper_bound

        projection_stage = self.projection_stage

        projector_id = self.projector_id

        projector_key = self.projector_key

        projector_label = self.projector_label

        relationship_mapping_count = self.relationship_mapping_count

        schema_current = self.schema_current

        source_asset_id = str(self.source_asset_id)

        source_asset_kind = self.source_asset_kind

        source_materialization_id: None | str
        if isinstance(self.source_materialization_id, UUID):
            source_materialization_id = str(self.source_materialization_id)
        else:
            source_materialization_id = self.source_materialization_id

        stage_order = self.stage_order

        validation_errors = self.validation_errors

        last_run: dict[str, Any] | None | Unset
        if isinstance(self.last_run, Unset):
            last_run = UNSET
        elif isinstance(self.last_run, TabularOntologyProjectorLastRunRead):
            last_run = self.last_run.to_dict()
        else:
            last_run = self.last_run

        relationship_projectors: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.relationship_projectors, Unset):
            relationship_projectors = []
            for relationship_projectors_item_data in self.relationship_projectors:
                relationship_projectors_item = relationship_projectors_item_data.to_dict()
                relationship_projectors.append(relationship_projectors_item)

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "aggregation": aggregation,
                "checkpoint_asset_keys": checkpoint_asset_keys,
                "dispatches_on_event": dispatches_on_event,
                "graph_eligible": graph_eligible,
                "graph_eligible_reason": graph_eligible_reason,
                "identity_columns": identity_columns,
                "missing_required_fields": missing_required_fields,
                "policy_id": policy_id,
                "policy_mode": policy_mode,
                "preview_entity_count": preview_entity_count,
                "preview_entity_count_is_upper_bound": preview_entity_count_is_upper_bound,
                "projection_stage": projection_stage,
                "projector_id": projector_id,
                "projector_key": projector_key,
                "projector_label": projector_label,
                "relationship_mapping_count": relationship_mapping_count,
                "schema_current": schema_current,
                "source_asset_id": source_asset_id,
                "source_asset_kind": source_asset_kind,
                "source_materialization_id": source_materialization_id,
                "stage_order": stage_order,
                "validation_errors": validation_errors,
            }
        )
        if last_run is not UNSET:
            field_dict["last_run"] = last_run
        if relationship_projectors is not UNSET:
            field_dict["relationship_projectors"] = relationship_projectors

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.tabular_ontology_projector_last_run_read import TabularOntologyProjectorLastRunRead  # noqa: PLC0415
        from ..models.tabular_ontology_relationship_projector_status_read import (
            TabularOntologyRelationshipProjectorStatusRead,  # noqa: PLC0415
        )

        d = dict(src_dict)
        aggregation = d.pop("aggregation")

        checkpoint_asset_keys = cast(list[str], d.pop("checkpoint_asset_keys"))

        dispatches_on_event = d.pop("dispatches_on_event")

        graph_eligible = d.pop("graph_eligible")

        graph_eligible_reason = d.pop("graph_eligible_reason")

        identity_columns = cast(list[str], d.pop("identity_columns"))

        missing_required_fields = cast(list[str], d.pop("missing_required_fields"))

        policy_id = d.pop("policy_id")

        policy_mode = d.pop("policy_mode")

        def _parse_preview_entity_count(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        preview_entity_count = _parse_preview_entity_count(d.pop("preview_entity_count"))

        preview_entity_count_is_upper_bound = d.pop("preview_entity_count_is_upper_bound")

        projection_stage = d.pop("projection_stage")

        projector_id = d.pop("projector_id")

        projector_key = d.pop("projector_key")

        projector_label = d.pop("projector_label")

        relationship_mapping_count = d.pop("relationship_mapping_count")

        schema_current = d.pop("schema_current")

        source_asset_id = UUID(d.pop("source_asset_id"))

        source_asset_kind = d.pop("source_asset_kind")

        def _parse_source_materialization_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                source_materialization_id_type_0 = UUID(data)

                return source_materialization_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        source_materialization_id = _parse_source_materialization_id(d.pop("source_materialization_id"))

        stage_order = cast(list[str], d.pop("stage_order"))

        validation_errors = cast(list[str], d.pop("validation_errors"))

        def _parse_last_run(data: object) -> None | TabularOntologyProjectorLastRunRead | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                last_run_type_0 = TabularOntologyProjectorLastRunRead.from_dict(data)

                return last_run_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | TabularOntologyProjectorLastRunRead | Unset, data)

        last_run = _parse_last_run(d.pop("last_run", UNSET))

        _relationship_projectors = d.pop("relationship_projectors", UNSET)
        relationship_projectors: list[TabularOntologyRelationshipProjectorStatusRead] | Unset = UNSET
        if _relationship_projectors is not UNSET:
            relationship_projectors = []
            for relationship_projectors_item_data in _relationship_projectors:
                relationship_projectors_item = TabularOntologyRelationshipProjectorStatusRead.from_dict(
                    relationship_projectors_item_data
                )

                relationship_projectors.append(relationship_projectors_item)

        tabular_ontology_projector_status_read = cls(
            aggregation=aggregation,
            checkpoint_asset_keys=checkpoint_asset_keys,
            dispatches_on_event=dispatches_on_event,
            graph_eligible=graph_eligible,
            graph_eligible_reason=graph_eligible_reason,
            identity_columns=identity_columns,
            missing_required_fields=missing_required_fields,
            policy_id=policy_id,
            policy_mode=policy_mode,
            preview_entity_count=preview_entity_count,
            preview_entity_count_is_upper_bound=preview_entity_count_is_upper_bound,
            projection_stage=projection_stage,
            projector_id=projector_id,
            projector_key=projector_key,
            projector_label=projector_label,
            relationship_mapping_count=relationship_mapping_count,
            schema_current=schema_current,
            source_asset_id=source_asset_id,
            source_asset_kind=source_asset_kind,
            source_materialization_id=source_materialization_id,
            stage_order=stage_order,
            validation_errors=validation_errors,
            last_run=last_run,
            relationship_projectors=relationship_projectors,
        )

        tabular_ontology_projector_status_read.additional_properties = d
        return tabular_ontology_projector_status_read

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
