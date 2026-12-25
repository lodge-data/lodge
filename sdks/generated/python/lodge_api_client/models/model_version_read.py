from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.model_version_read_source_kind import ModelVersionReadSourceKind
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.model_version_read_input_schema import ModelVersionReadInputSchema
    from ..models.model_version_read_metrics_summary import ModelVersionReadMetricsSummary
    from ..models.model_version_read_output_schema import ModelVersionReadOutputSchema
    from ..models.model_version_read_training_summary import ModelVersionReadTrainingSummary


T = TypeVar("T", bound="ModelVersionRead")


@_attrs_define
class ModelVersionRead:
    """
    Attributes:
        approval_evaluation_run_id (None | UUID):
        approved_at (datetime.datetime | None):
        approved_by (None | UUID):
        artifact_sha256 (str):
        artifact_size_bytes (int):
        created_at (datetime.datetime):
        created_by (UUID):
        environment_lock_sha256 (None | str):
        id (UUID):
        input_schema (ModelVersionReadInputSchema):
        manifest_sha256 (str):
        metrics_summary (ModelVersionReadMetricsSummary):
        model_id (UUID):
        output_schema (ModelVersionReadOutputSchema):
        project_branch_id (None | UUID):
        project_id (UUID):
        retired_at (datetime.datetime | None):
        runtime_kind (str):
        state (str):
        training_run_id (None | UUID):
        version (int):
        approval_note (None | str | Unset):
        source_kind (ModelVersionReadSourceKind | Unset):  Default: ModelVersionReadSourceKind.TRAINING_RUN.
        training_summary (ModelVersionReadTrainingSummary | Unset):
    """

    approval_evaluation_run_id: None | UUID
    approved_at: datetime.datetime | None
    approved_by: None | UUID
    artifact_sha256: str
    artifact_size_bytes: int
    created_at: datetime.datetime
    created_by: UUID
    environment_lock_sha256: None | str
    id: UUID
    input_schema: ModelVersionReadInputSchema
    manifest_sha256: str
    metrics_summary: ModelVersionReadMetricsSummary
    model_id: UUID
    output_schema: ModelVersionReadOutputSchema
    project_branch_id: None | UUID
    project_id: UUID
    retired_at: datetime.datetime | None
    runtime_kind: str
    state: str
    training_run_id: None | UUID
    version: int
    approval_note: None | str | Unset = UNSET
    source_kind: ModelVersionReadSourceKind | Unset = ModelVersionReadSourceKind.TRAINING_RUN
    training_summary: ModelVersionReadTrainingSummary | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        approval_evaluation_run_id: None | str
        if isinstance(self.approval_evaluation_run_id, UUID):
            approval_evaluation_run_id = str(self.approval_evaluation_run_id)
        else:
            approval_evaluation_run_id = self.approval_evaluation_run_id

        approved_at: None | str
        if isinstance(self.approved_at, datetime.datetime):
            approved_at = self.approved_at.isoformat()
        else:
            approved_at = self.approved_at

        approved_by: None | str
        if isinstance(self.approved_by, UUID):
            approved_by = str(self.approved_by)
        else:
            approved_by = self.approved_by

        artifact_sha256 = self.artifact_sha256

        artifact_size_bytes = self.artifact_size_bytes

        created_at = self.created_at.isoformat()

        created_by = str(self.created_by)

        environment_lock_sha256: None | str
        environment_lock_sha256 = self.environment_lock_sha256

        id = str(self.id)

        input_schema = self.input_schema.to_dict()

        manifest_sha256 = self.manifest_sha256

        metrics_summary = self.metrics_summary.to_dict()

        model_id = str(self.model_id)

        output_schema = self.output_schema.to_dict()

        project_branch_id: None | str
        if isinstance(self.project_branch_id, UUID):
            project_branch_id = str(self.project_branch_id)
        else:
            project_branch_id = self.project_branch_id

        project_id = str(self.project_id)

        retired_at: None | str
        if isinstance(self.retired_at, datetime.datetime):
            retired_at = self.retired_at.isoformat()
        else:
            retired_at = self.retired_at

        runtime_kind = self.runtime_kind

        state = self.state

        training_run_id: None | str
        if isinstance(self.training_run_id, UUID):
            training_run_id = str(self.training_run_id)
        else:
            training_run_id = self.training_run_id

        version = self.version

        approval_note: None | str | Unset
        if isinstance(self.approval_note, Unset):
            approval_note = UNSET
        else:
            approval_note = self.approval_note

        source_kind: str | Unset = UNSET
        if not isinstance(self.source_kind, Unset):
            source_kind = self.source_kind.value

        training_summary: dict[str, Any] | Unset = UNSET
        if not isinstance(self.training_summary, Unset):
            training_summary = self.training_summary.to_dict()

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "approval_evaluation_run_id": approval_evaluation_run_id,
                "approved_at": approved_at,
                "approved_by": approved_by,
                "artifact_sha256": artifact_sha256,
                "artifact_size_bytes": artifact_size_bytes,
                "created_at": created_at,
                "created_by": created_by,
                "environment_lock_sha256": environment_lock_sha256,
                "id": id,
                "input_schema": input_schema,
                "manifest_sha256": manifest_sha256,
                "metrics_summary": metrics_summary,
                "model_id": model_id,
                "output_schema": output_schema,
                "project_branch_id": project_branch_id,
                "project_id": project_id,
                "retired_at": retired_at,
                "runtime_kind": runtime_kind,
                "state": state,
                "training_run_id": training_run_id,
                "version": version,
            }
        )
        if approval_note is not UNSET:
            field_dict["approval_note"] = approval_note
        if source_kind is not UNSET:
            field_dict["source_kind"] = source_kind
        if training_summary is not UNSET:
            field_dict["training_summary"] = training_summary

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.model_version_read_input_schema import ModelVersionReadInputSchema  # noqa: PLC0415
        from ..models.model_version_read_metrics_summary import ModelVersionReadMetricsSummary  # noqa: PLC0415
        from ..models.model_version_read_output_schema import ModelVersionReadOutputSchema  # noqa: PLC0415
        from ..models.model_version_read_training_summary import ModelVersionReadTrainingSummary  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_approval_evaluation_run_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                approval_evaluation_run_id_type_0 = UUID(data)

                return approval_evaluation_run_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        approval_evaluation_run_id = _parse_approval_evaluation_run_id(d.pop("approval_evaluation_run_id"))

        def _parse_approved_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                approved_at_type_0 = datetime.datetime.fromisoformat(data)

                return approved_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        approved_at = _parse_approved_at(d.pop("approved_at"))

        def _parse_approved_by(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                approved_by_type_0 = UUID(data)

                return approved_by_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        approved_by = _parse_approved_by(d.pop("approved_by"))

        artifact_sha256 = d.pop("artifact_sha256")

        artifact_size_bytes = d.pop("artifact_size_bytes")

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        created_by = UUID(d.pop("created_by"))

        def _parse_environment_lock_sha256(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        environment_lock_sha256 = _parse_environment_lock_sha256(d.pop("environment_lock_sha256"))

        id = UUID(d.pop("id"))

        input_schema = ModelVersionReadInputSchema.from_dict(d.pop("input_schema"))

        manifest_sha256 = d.pop("manifest_sha256")

        metrics_summary = ModelVersionReadMetricsSummary.from_dict(d.pop("metrics_summary"))

        model_id = UUID(d.pop("model_id"))

        output_schema = ModelVersionReadOutputSchema.from_dict(d.pop("output_schema"))

        def _parse_project_branch_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                project_branch_id_type_0 = UUID(data)

                return project_branch_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        project_branch_id = _parse_project_branch_id(d.pop("project_branch_id"))

        project_id = UUID(d.pop("project_id"))

        def _parse_retired_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                retired_at_type_0 = datetime.datetime.fromisoformat(data)

                return retired_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        retired_at = _parse_retired_at(d.pop("retired_at"))

        runtime_kind = d.pop("runtime_kind")

        state = d.pop("state")

        def _parse_training_run_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                training_run_id_type_0 = UUID(data)

                return training_run_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        training_run_id = _parse_training_run_id(d.pop("training_run_id"))

        version = d.pop("version")

        def _parse_approval_note(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        approval_note = _parse_approval_note(d.pop("approval_note", UNSET))

        _source_kind = d.pop("source_kind", UNSET)
        source_kind: ModelVersionReadSourceKind | Unset
        if isinstance(_source_kind, Unset):
            source_kind = UNSET
        else:
            source_kind = ModelVersionReadSourceKind(_source_kind)

        _training_summary = d.pop("training_summary", UNSET)
        training_summary: ModelVersionReadTrainingSummary | Unset
        if isinstance(_training_summary, Unset):
            training_summary = UNSET
        else:
            training_summary = ModelVersionReadTrainingSummary.from_dict(_training_summary)

        model_version_read = cls(
            approval_evaluation_run_id=approval_evaluation_run_id,
            approved_at=approved_at,
            approved_by=approved_by,
            artifact_sha256=artifact_sha256,
            artifact_size_bytes=artifact_size_bytes,
            created_at=created_at,
            created_by=created_by,
            environment_lock_sha256=environment_lock_sha256,
            id=id,
            input_schema=input_schema,
            manifest_sha256=manifest_sha256,
            metrics_summary=metrics_summary,
            model_id=model_id,
            output_schema=output_schema,
            project_branch_id=project_branch_id,
            project_id=project_id,
            retired_at=retired_at,
            runtime_kind=runtime_kind,
            state=state,
            training_run_id=training_run_id,
            version=version,
            approval_note=approval_note,
            source_kind=source_kind,
            training_summary=training_summary,
        )

        model_version_read.additional_properties = d
        return model_version_read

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
