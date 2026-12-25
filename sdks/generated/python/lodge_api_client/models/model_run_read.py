from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.model_run_read_input_bindings_item import ModelRunReadInputBindingsItem
    from ..models.model_run_read_progress import ModelRunReadProgress
    from ..models.model_run_read_result_summary_type_0 import ModelRunReadResultSummaryType0


T = TypeVar("T", bound="ModelRunRead")


@_attrs_define
class ModelRunRead:
    """
    Attributes:
        accrued_cost_microusd (int):
        actual_cost_microusd (int | None):
        admitted_at (datetime.datetime):
        cancel_requested_at (datetime.datetime | None):
        completed_at (datetime.datetime | None):
        compute_profile_id (UUID):
        cost_currency (str):
        cost_reconciled_at (datetime.datetime | None):
        cost_reconciliation_attempts (int):
        cost_reconciliation_status (str):
        created_at (datetime.datetime):
        id (UUID):
        input_bindings (list[ModelRunReadInputBindingsItem]):
        max_runtime_seconds (int):
        model_id (UUID):
        output_datatable_id (None | UUID):
        output_model_version_id (None | UUID):
        phase (str):
        progress (ModelRunReadProgress):
        project_branch_id (None | UUID):
        project_id (UUID):
        provider (str):
        provider_job_id (None | str):
        requested_instances (int):
        reserved_cost_microusd (int):
        run_kind (str):
        source_model_version_id (None | UUID):
        started_at (datetime.datetime | None):
        status (str):
        terminal_error_code (None | str):
        terminal_error_message (None | str):
        updated_at (datetime.datetime):
        result_summary (ModelRunReadResultSummaryType0 | None | Unset):
        source_draft_revision (int | None | Unset):
    """

    accrued_cost_microusd: int
    actual_cost_microusd: int | None
    admitted_at: datetime.datetime
    cancel_requested_at: datetime.datetime | None
    completed_at: datetime.datetime | None
    compute_profile_id: UUID
    cost_currency: str
    cost_reconciled_at: datetime.datetime | None
    cost_reconciliation_attempts: int
    cost_reconciliation_status: str
    created_at: datetime.datetime
    id: UUID
    input_bindings: list[ModelRunReadInputBindingsItem]
    max_runtime_seconds: int
    model_id: UUID
    output_datatable_id: None | UUID
    output_model_version_id: None | UUID
    phase: str
    progress: ModelRunReadProgress
    project_branch_id: None | UUID
    project_id: UUID
    provider: str
    provider_job_id: None | str
    requested_instances: int
    reserved_cost_microusd: int
    run_kind: str
    source_model_version_id: None | UUID
    started_at: datetime.datetime | None
    status: str
    terminal_error_code: None | str
    terminal_error_message: None | str
    updated_at: datetime.datetime
    result_summary: ModelRunReadResultSummaryType0 | None | Unset = UNSET
    source_draft_revision: int | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.model_run_read_result_summary_type_0 import ModelRunReadResultSummaryType0  # noqa: PLC0415

        accrued_cost_microusd = self.accrued_cost_microusd

        actual_cost_microusd: int | None
        actual_cost_microusd = self.actual_cost_microusd

        admitted_at = self.admitted_at.isoformat()

        cancel_requested_at: None | str
        if isinstance(self.cancel_requested_at, datetime.datetime):
            cancel_requested_at = self.cancel_requested_at.isoformat()
        else:
            cancel_requested_at = self.cancel_requested_at

        completed_at: None | str
        if isinstance(self.completed_at, datetime.datetime):
            completed_at = self.completed_at.isoformat()
        else:
            completed_at = self.completed_at

        compute_profile_id = str(self.compute_profile_id)

        cost_currency = self.cost_currency

        cost_reconciled_at: None | str
        if isinstance(self.cost_reconciled_at, datetime.datetime):
            cost_reconciled_at = self.cost_reconciled_at.isoformat()
        else:
            cost_reconciled_at = self.cost_reconciled_at

        cost_reconciliation_attempts = self.cost_reconciliation_attempts

        cost_reconciliation_status = self.cost_reconciliation_status

        created_at = self.created_at.isoformat()

        id = str(self.id)

        input_bindings = []
        for input_bindings_item_data in self.input_bindings:
            input_bindings_item = input_bindings_item_data.to_dict()
            input_bindings.append(input_bindings_item)

        max_runtime_seconds = self.max_runtime_seconds

        model_id = str(self.model_id)

        output_datatable_id: None | str
        if isinstance(self.output_datatable_id, UUID):
            output_datatable_id = str(self.output_datatable_id)
        else:
            output_datatable_id = self.output_datatable_id

        output_model_version_id: None | str
        if isinstance(self.output_model_version_id, UUID):
            output_model_version_id = str(self.output_model_version_id)
        else:
            output_model_version_id = self.output_model_version_id

        phase = self.phase

        progress = self.progress.to_dict()

        project_branch_id: None | str
        if isinstance(self.project_branch_id, UUID):
            project_branch_id = str(self.project_branch_id)
        else:
            project_branch_id = self.project_branch_id

        project_id = str(self.project_id)

        provider = self.provider

        provider_job_id: None | str
        provider_job_id = self.provider_job_id

        requested_instances = self.requested_instances

        reserved_cost_microusd = self.reserved_cost_microusd

        run_kind = self.run_kind

        source_model_version_id: None | str
        if isinstance(self.source_model_version_id, UUID):
            source_model_version_id = str(self.source_model_version_id)
        else:
            source_model_version_id = self.source_model_version_id

        started_at: None | str
        if isinstance(self.started_at, datetime.datetime):
            started_at = self.started_at.isoformat()
        else:
            started_at = self.started_at

        status = self.status

        terminal_error_code: None | str
        terminal_error_code = self.terminal_error_code

        terminal_error_message: None | str
        terminal_error_message = self.terminal_error_message

        updated_at = self.updated_at.isoformat()

        result_summary: dict[str, Any] | None | Unset
        if isinstance(self.result_summary, Unset):
            result_summary = UNSET
        elif isinstance(self.result_summary, ModelRunReadResultSummaryType0):
            result_summary = self.result_summary.to_dict()
        else:
            result_summary = self.result_summary

        source_draft_revision: int | None | Unset
        if isinstance(self.source_draft_revision, Unset):
            source_draft_revision = UNSET
        else:
            source_draft_revision = self.source_draft_revision

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "accrued_cost_microusd": accrued_cost_microusd,
                "actual_cost_microusd": actual_cost_microusd,
                "admitted_at": admitted_at,
                "cancel_requested_at": cancel_requested_at,
                "completed_at": completed_at,
                "compute_profile_id": compute_profile_id,
                "cost_currency": cost_currency,
                "cost_reconciled_at": cost_reconciled_at,
                "cost_reconciliation_attempts": cost_reconciliation_attempts,
                "cost_reconciliation_status": cost_reconciliation_status,
                "created_at": created_at,
                "id": id,
                "input_bindings": input_bindings,
                "max_runtime_seconds": max_runtime_seconds,
                "model_id": model_id,
                "output_datatable_id": output_datatable_id,
                "output_model_version_id": output_model_version_id,
                "phase": phase,
                "progress": progress,
                "project_branch_id": project_branch_id,
                "project_id": project_id,
                "provider": provider,
                "provider_job_id": provider_job_id,
                "requested_instances": requested_instances,
                "reserved_cost_microusd": reserved_cost_microusd,
                "run_kind": run_kind,
                "source_model_version_id": source_model_version_id,
                "started_at": started_at,
                "status": status,
                "terminal_error_code": terminal_error_code,
                "terminal_error_message": terminal_error_message,
                "updated_at": updated_at,
            }
        )
        if result_summary is not UNSET:
            field_dict["result_summary"] = result_summary
        if source_draft_revision is not UNSET:
            field_dict["source_draft_revision"] = source_draft_revision

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.model_run_read_input_bindings_item import ModelRunReadInputBindingsItem  # noqa: PLC0415
        from ..models.model_run_read_progress import ModelRunReadProgress  # noqa: PLC0415
        from ..models.model_run_read_result_summary_type_0 import ModelRunReadResultSummaryType0  # noqa: PLC0415

        d = dict(src_dict)
        accrued_cost_microusd = d.pop("accrued_cost_microusd")

        def _parse_actual_cost_microusd(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        actual_cost_microusd = _parse_actual_cost_microusd(d.pop("actual_cost_microusd"))

        admitted_at = datetime.datetime.fromisoformat(d.pop("admitted_at"))

        def _parse_cancel_requested_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                cancel_requested_at_type_0 = datetime.datetime.fromisoformat(data)

                return cancel_requested_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        cancel_requested_at = _parse_cancel_requested_at(d.pop("cancel_requested_at"))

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

        compute_profile_id = UUID(d.pop("compute_profile_id"))

        cost_currency = d.pop("cost_currency")

        def _parse_cost_reconciled_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                cost_reconciled_at_type_0 = datetime.datetime.fromisoformat(data)

                return cost_reconciled_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        cost_reconciled_at = _parse_cost_reconciled_at(d.pop("cost_reconciled_at"))

        cost_reconciliation_attempts = d.pop("cost_reconciliation_attempts")

        cost_reconciliation_status = d.pop("cost_reconciliation_status")

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        id = UUID(d.pop("id"))

        input_bindings = []
        _input_bindings = d.pop("input_bindings")
        for input_bindings_item_data in _input_bindings:
            input_bindings_item = ModelRunReadInputBindingsItem.from_dict(input_bindings_item_data)

            input_bindings.append(input_bindings_item)

        max_runtime_seconds = d.pop("max_runtime_seconds")

        model_id = UUID(d.pop("model_id"))

        def _parse_output_datatable_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                output_datatable_id_type_0 = UUID(data)

                return output_datatable_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        output_datatable_id = _parse_output_datatable_id(d.pop("output_datatable_id"))

        def _parse_output_model_version_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                output_model_version_id_type_0 = UUID(data)

                return output_model_version_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        output_model_version_id = _parse_output_model_version_id(d.pop("output_model_version_id"))

        phase = d.pop("phase")

        progress = ModelRunReadProgress.from_dict(d.pop("progress"))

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

        provider = d.pop("provider")

        def _parse_provider_job_id(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        provider_job_id = _parse_provider_job_id(d.pop("provider_job_id"))

        requested_instances = d.pop("requested_instances")

        reserved_cost_microusd = d.pop("reserved_cost_microusd")

        run_kind = d.pop("run_kind")

        def _parse_source_model_version_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                source_model_version_id_type_0 = UUID(data)

                return source_model_version_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        source_model_version_id = _parse_source_model_version_id(d.pop("source_model_version_id"))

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

        def _parse_terminal_error_code(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        terminal_error_code = _parse_terminal_error_code(d.pop("terminal_error_code"))

        def _parse_terminal_error_message(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        terminal_error_message = _parse_terminal_error_message(d.pop("terminal_error_message"))

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        def _parse_result_summary(data: object) -> ModelRunReadResultSummaryType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                result_summary_type_0 = ModelRunReadResultSummaryType0.from_dict(data)

                return result_summary_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(ModelRunReadResultSummaryType0 | None | Unset, data)

        result_summary = _parse_result_summary(d.pop("result_summary", UNSET))

        def _parse_source_draft_revision(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        source_draft_revision = _parse_source_draft_revision(d.pop("source_draft_revision", UNSET))

        model_run_read = cls(
            accrued_cost_microusd=accrued_cost_microusd,
            actual_cost_microusd=actual_cost_microusd,
            admitted_at=admitted_at,
            cancel_requested_at=cancel_requested_at,
            completed_at=completed_at,
            compute_profile_id=compute_profile_id,
            cost_currency=cost_currency,
            cost_reconciled_at=cost_reconciled_at,
            cost_reconciliation_attempts=cost_reconciliation_attempts,
            cost_reconciliation_status=cost_reconciliation_status,
            created_at=created_at,
            id=id,
            input_bindings=input_bindings,
            max_runtime_seconds=max_runtime_seconds,
            model_id=model_id,
            output_datatable_id=output_datatable_id,
            output_model_version_id=output_model_version_id,
            phase=phase,
            progress=progress,
            project_branch_id=project_branch_id,
            project_id=project_id,
            provider=provider,
            provider_job_id=provider_job_id,
            requested_instances=requested_instances,
            reserved_cost_microusd=reserved_cost_microusd,
            run_kind=run_kind,
            source_model_version_id=source_model_version_id,
            started_at=started_at,
            status=status,
            terminal_error_code=terminal_error_code,
            terminal_error_message=terminal_error_message,
            updated_at=updated_at,
            result_summary=result_summary,
            source_draft_revision=source_draft_revision,
        )

        model_run_read.additional_properties = d
        return model_run_read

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
