from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.managed_pipeline_run_node_read_counts import ManagedPipelineRunNodeReadCounts
    from ..models.managed_pipeline_run_node_read_error_samples_item import ManagedPipelineRunNodeReadErrorSamplesItem
    from ..models.managed_pipeline_run_node_read_input_fingerprints import ManagedPipelineRunNodeReadInputFingerprints
    from ..models.managed_pipeline_run_node_read_output_assets_item import ManagedPipelineRunNodeReadOutputAssetsItem


T = TypeVar("T", bound="ManagedPipelineRunNodeRead")


@_attrs_define
class ManagedPipelineRunNodeRead:
    """
    Attributes:
        attempt_count (int):
        completed_at (datetime.datetime | None):
        counts (ManagedPipelineRunNodeReadCounts):
        created_at (datetime.datetime):
        definition_id (UUID):
        error_samples (list[ManagedPipelineRunNodeReadErrorSamplesItem]):
        id (UUID):
        input_fingerprints (ManagedPipelineRunNodeReadInputFingerprints):
        node_id (None | UUID):
        node_key (str):
        node_type (str):
        output_assets (list[ManagedPipelineRunNodeReadOutputAssetsItem]):
        project_id (UUID):
        run_id (UUID):
        skipped_reason (None | str):
        started_at (datetime.datetime | None):
        status (str):
        updated_at (datetime.datetime):
        content_withheld_reason (None | str | Unset):
        error_code (None | str | Unset):
    """

    attempt_count: int
    completed_at: datetime.datetime | None
    counts: ManagedPipelineRunNodeReadCounts
    created_at: datetime.datetime
    definition_id: UUID
    error_samples: list[ManagedPipelineRunNodeReadErrorSamplesItem]
    id: UUID
    input_fingerprints: ManagedPipelineRunNodeReadInputFingerprints
    node_id: None | UUID
    node_key: str
    node_type: str
    output_assets: list[ManagedPipelineRunNodeReadOutputAssetsItem]
    project_id: UUID
    run_id: UUID
    skipped_reason: None | str
    started_at: datetime.datetime | None
    status: str
    updated_at: datetime.datetime
    content_withheld_reason: None | str | Unset = UNSET
    error_code: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        attempt_count = self.attempt_count

        completed_at: None | str
        if isinstance(self.completed_at, datetime.datetime):
            completed_at = self.completed_at.isoformat()
        else:
            completed_at = self.completed_at

        counts = self.counts.to_dict()

        created_at = self.created_at.isoformat()

        definition_id = str(self.definition_id)

        error_samples = []
        for error_samples_item_data in self.error_samples:
            error_samples_item = error_samples_item_data.to_dict()
            error_samples.append(error_samples_item)

        id = str(self.id)

        input_fingerprints = self.input_fingerprints.to_dict()

        node_id: None | str
        if isinstance(self.node_id, UUID):
            node_id = str(self.node_id)
        else:
            node_id = self.node_id

        node_key = self.node_key

        node_type = self.node_type

        output_assets = []
        for output_assets_item_data in self.output_assets:
            output_assets_item = output_assets_item_data.to_dict()
            output_assets.append(output_assets_item)

        project_id = str(self.project_id)

        run_id = str(self.run_id)

        skipped_reason: None | str
        skipped_reason = self.skipped_reason

        started_at: None | str
        if isinstance(self.started_at, datetime.datetime):
            started_at = self.started_at.isoformat()
        else:
            started_at = self.started_at

        status = self.status

        updated_at = self.updated_at.isoformat()

        content_withheld_reason: None | str | Unset
        if isinstance(self.content_withheld_reason, Unset):
            content_withheld_reason = UNSET
        else:
            content_withheld_reason = self.content_withheld_reason

        error_code: None | str | Unset
        if isinstance(self.error_code, Unset):
            error_code = UNSET
        else:
            error_code = self.error_code

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "attempt_count": attempt_count,
                "completed_at": completed_at,
                "counts": counts,
                "created_at": created_at,
                "definition_id": definition_id,
                "error_samples": error_samples,
                "id": id,
                "input_fingerprints": input_fingerprints,
                "node_id": node_id,
                "node_key": node_key,
                "node_type": node_type,
                "output_assets": output_assets,
                "project_id": project_id,
                "run_id": run_id,
                "skipped_reason": skipped_reason,
                "started_at": started_at,
                "status": status,
                "updated_at": updated_at,
            }
        )
        if content_withheld_reason is not UNSET:
            field_dict["content_withheld_reason"] = content_withheld_reason
        if error_code is not UNSET:
            field_dict["error_code"] = error_code

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.managed_pipeline_run_node_read_counts import ManagedPipelineRunNodeReadCounts  # noqa: PLC0415
        from ..models.managed_pipeline_run_node_read_error_samples_item import (
            ManagedPipelineRunNodeReadErrorSamplesItem,  # noqa: PLC0415
        )
        from ..models.managed_pipeline_run_node_read_input_fingerprints import (
            ManagedPipelineRunNodeReadInputFingerprints,  # noqa: PLC0415
        )
        from ..models.managed_pipeline_run_node_read_output_assets_item import (
            ManagedPipelineRunNodeReadOutputAssetsItem,  # noqa: PLC0415
        )

        d = dict(src_dict)
        attempt_count = d.pop("attempt_count")

        def _parse_completed_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                completed_at_type_0 = datetime.datetime.fromisoformat(data)

                return completed_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        completed_at = _parse_completed_at(d.pop("completed_at"))

        counts = ManagedPipelineRunNodeReadCounts.from_dict(d.pop("counts"))

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        definition_id = UUID(d.pop("definition_id"))

        error_samples = []
        _error_samples = d.pop("error_samples")
        for error_samples_item_data in _error_samples:
            error_samples_item = ManagedPipelineRunNodeReadErrorSamplesItem.from_dict(error_samples_item_data)

            error_samples.append(error_samples_item)

        id = UUID(d.pop("id"))

        input_fingerprints = ManagedPipelineRunNodeReadInputFingerprints.from_dict(d.pop("input_fingerprints"))

        def _parse_node_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                node_id_type_0 = UUID(data)

                return node_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        node_id = _parse_node_id(d.pop("node_id"))

        node_key = d.pop("node_key")

        node_type = d.pop("node_type")

        output_assets = []
        _output_assets = d.pop("output_assets")
        for output_assets_item_data in _output_assets:
            output_assets_item = ManagedPipelineRunNodeReadOutputAssetsItem.from_dict(output_assets_item_data)

            output_assets.append(output_assets_item)

        project_id = UUID(d.pop("project_id"))

        run_id = UUID(d.pop("run_id"))

        def _parse_skipped_reason(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        skipped_reason = _parse_skipped_reason(d.pop("skipped_reason"))

        def _parse_started_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                started_at_type_0 = datetime.datetime.fromisoformat(data)

                return started_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        started_at = _parse_started_at(d.pop("started_at"))

        status = d.pop("status")

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        def _parse_content_withheld_reason(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        content_withheld_reason = _parse_content_withheld_reason(d.pop("content_withheld_reason", UNSET))

        def _parse_error_code(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        error_code = _parse_error_code(d.pop("error_code", UNSET))

        managed_pipeline_run_node_read = cls(
            attempt_count=attempt_count,
            completed_at=completed_at,
            counts=counts,
            created_at=created_at,
            definition_id=definition_id,
            error_samples=error_samples,
            id=id,
            input_fingerprints=input_fingerprints,
            node_id=node_id,
            node_key=node_key,
            node_type=node_type,
            output_assets=output_assets,
            project_id=project_id,
            run_id=run_id,
            skipped_reason=skipped_reason,
            started_at=started_at,
            status=status,
            updated_at=updated_at,
            content_withheld_reason=content_withheld_reason,
            error_code=error_code,
        )

        managed_pipeline_run_node_read.additional_properties = d
        return managed_pipeline_run_node_read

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
