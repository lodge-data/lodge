from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.editable_surface import EditableSurface
    from ..models.operation_run_read_effect_schema import OperationRunReadEffectSchema
    from ..models.operation_run_read_parameter_schema import OperationRunReadParameterSchema
    from ..models.operation_run_read_parameters import OperationRunReadParameters
    from ..models.operation_run_read_policy_decision import OperationRunReadPolicyDecision
    from ..models.operation_run_read_result import OperationRunReadResult
    from ..models.operation_run_read_source_refs_item import OperationRunReadSourceRefsItem
    from ..models.run_file_deliverable import RunFileDeliverable


T = TypeVar("T", bound="OperationRunRead")


@_attrs_define
class OperationRunRead:
    """
    Attributes:
        approved_at (datetime.datetime | None):
        approved_by (None | UUID):
        cancel_requested_at (datetime.datetime | None):
        created_at (datetime.datetime):
        error (None | str):
        executed_at (datetime.datetime | None):
        executed_by (None | UUID):
        id (UUID):
        managed_pipeline_run_id (None | UUID):
        managed_pipeline_run_node_id (None | UUID):
        operation_type_id (UUID):
        parameters (OperationRunReadParameters):
        policy_decision (OperationRunReadPolicyDecision):
        project_branch_id (None | UUID):
        project_id (UUID):
        proposed_by (None | UUID):
        proposed_by_kind (str):
        result (OperationRunReadResult):
        source_refs (list[OperationRunReadSourceRefsItem]):
        status (str):
        target_entity_id (UUID):
        target_entity_ids (list[str]):
        updated_at (datetime.datetime):
        approved_by_display_name (None | str | Unset):
        can_approve (bool | None | Unset):
        editable_fields (EditableSurface | None | Unset):
        effect_schema (OperationRunReadEffectSchema | Unset):
        executed_by_display_name (None | str | Unset):
        executed_operation_type_revision_id (None | Unset | UUID):
        execution_adapter (None | str | Unset):
        function_source_sha256 (None | str | Unset):
        operation_display_name (None | str | Unset):
        operation_name (None | str | Unset):
        operation_type_revision_id (None | Unset | UUID):
        output_reviewed_at (datetime.datetime | None | Unset):
        output_reviewed_by (None | Unset | UUID):
        output_reviewed_by_display_name (None | str | Unset):
        parameter_schema (OperationRunReadParameterSchema | Unset):
        parameters_withheld (bool | Unset):  Default: False.
        policy_decision_withheld (bool | Unset):  Default: False.
        progress_detail (None | str | Unset):
        progress_detail_withheld (bool | Unset):  Default: False.
        progress_stage (None | str | Unset):
        progress_stages_completed (int | Unset):  Default: 0.
        progress_status (None | str | Unset):
        proposed_by_display_name (None | str | Unset):
        result_withheld (bool | Unset):  Default: False.
        review_decisions (list[str] | Unset):
        review_version (None | str | Unset):
        run_deliverables (list[RunFileDeliverable] | Unset):
        source_refs_withheld (bool | Unset):  Default: False.
        target_entity_name (None | str | Unset):
        tenant_id (None | Unset | UUID):
    """

    approved_at: datetime.datetime | None
    approved_by: None | UUID
    cancel_requested_at: datetime.datetime | None
    created_at: datetime.datetime
    error: None | str
    executed_at: datetime.datetime | None
    executed_by: None | UUID
    id: UUID
    managed_pipeline_run_id: None | UUID
    managed_pipeline_run_node_id: None | UUID
    operation_type_id: UUID
    parameters: OperationRunReadParameters
    policy_decision: OperationRunReadPolicyDecision
    project_branch_id: None | UUID
    project_id: UUID
    proposed_by: None | UUID
    proposed_by_kind: str
    result: OperationRunReadResult
    source_refs: list[OperationRunReadSourceRefsItem]
    status: str
    target_entity_id: UUID
    target_entity_ids: list[str]
    updated_at: datetime.datetime
    approved_by_display_name: None | str | Unset = UNSET
    can_approve: bool | None | Unset = UNSET
    editable_fields: EditableSurface | None | Unset = UNSET
    effect_schema: OperationRunReadEffectSchema | Unset = UNSET
    executed_by_display_name: None | str | Unset = UNSET
    executed_operation_type_revision_id: None | Unset | UUID = UNSET
    execution_adapter: None | str | Unset = UNSET
    function_source_sha256: None | str | Unset = UNSET
    operation_display_name: None | str | Unset = UNSET
    operation_name: None | str | Unset = UNSET
    operation_type_revision_id: None | Unset | UUID = UNSET
    output_reviewed_at: datetime.datetime | None | Unset = UNSET
    output_reviewed_by: None | Unset | UUID = UNSET
    output_reviewed_by_display_name: None | str | Unset = UNSET
    parameter_schema: OperationRunReadParameterSchema | Unset = UNSET
    parameters_withheld: bool | Unset = False
    policy_decision_withheld: bool | Unset = False
    progress_detail: None | str | Unset = UNSET
    progress_detail_withheld: bool | Unset = False
    progress_stage: None | str | Unset = UNSET
    progress_stages_completed: int | Unset = 0
    progress_status: None | str | Unset = UNSET
    proposed_by_display_name: None | str | Unset = UNSET
    result_withheld: bool | Unset = False
    review_decisions: list[str] | Unset = UNSET
    review_version: None | str | Unset = UNSET
    run_deliverables: list[RunFileDeliverable] | Unset = UNSET
    source_refs_withheld: bool | Unset = False
    target_entity_name: None | str | Unset = UNSET
    tenant_id: None | Unset | UUID = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.editable_surface import EditableSurface  # noqa: PLC0415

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

        cancel_requested_at: None | str
        if isinstance(self.cancel_requested_at, datetime.datetime):
            cancel_requested_at = self.cancel_requested_at.isoformat()
        else:
            cancel_requested_at = self.cancel_requested_at

        created_at = self.created_at.isoformat()

        error: None | str
        error = self.error

        executed_at: None | str
        if isinstance(self.executed_at, datetime.datetime):
            executed_at = self.executed_at.isoformat()
        else:
            executed_at = self.executed_at

        executed_by: None | str
        if isinstance(self.executed_by, UUID):
            executed_by = str(self.executed_by)
        else:
            executed_by = self.executed_by

        id = str(self.id)

        managed_pipeline_run_id: None | str
        if isinstance(self.managed_pipeline_run_id, UUID):
            managed_pipeline_run_id = str(self.managed_pipeline_run_id)
        else:
            managed_pipeline_run_id = self.managed_pipeline_run_id

        managed_pipeline_run_node_id: None | str
        if isinstance(self.managed_pipeline_run_node_id, UUID):
            managed_pipeline_run_node_id = str(self.managed_pipeline_run_node_id)
        else:
            managed_pipeline_run_node_id = self.managed_pipeline_run_node_id

        operation_type_id = str(self.operation_type_id)

        parameters = self.parameters.to_dict()

        policy_decision = self.policy_decision.to_dict()

        project_branch_id: None | str
        if isinstance(self.project_branch_id, UUID):
            project_branch_id = str(self.project_branch_id)
        else:
            project_branch_id = self.project_branch_id

        project_id = str(self.project_id)

        proposed_by: None | str
        if isinstance(self.proposed_by, UUID):
            proposed_by = str(self.proposed_by)
        else:
            proposed_by = self.proposed_by

        proposed_by_kind = self.proposed_by_kind

        result = self.result.to_dict()

        source_refs = []
        for source_refs_item_data in self.source_refs:
            source_refs_item = source_refs_item_data.to_dict()
            source_refs.append(source_refs_item)

        status = self.status

        target_entity_id = str(self.target_entity_id)

        target_entity_ids = self.target_entity_ids

        updated_at = self.updated_at.isoformat()

        approved_by_display_name: None | str | Unset
        if isinstance(self.approved_by_display_name, Unset):
            approved_by_display_name = UNSET
        else:
            approved_by_display_name = self.approved_by_display_name

        can_approve: bool | None | Unset
        if isinstance(self.can_approve, Unset):
            can_approve = UNSET
        else:
            can_approve = self.can_approve

        editable_fields: dict[str, Any] | None | Unset
        if isinstance(self.editable_fields, Unset):
            editable_fields = UNSET
        elif isinstance(self.editable_fields, EditableSurface):
            editable_fields = self.editable_fields.to_dict()
        else:
            editable_fields = self.editable_fields

        effect_schema: dict[str, Any] | Unset = UNSET
        if not isinstance(self.effect_schema, Unset):
            effect_schema = self.effect_schema.to_dict()

        executed_by_display_name: None | str | Unset
        if isinstance(self.executed_by_display_name, Unset):
            executed_by_display_name = UNSET
        else:
            executed_by_display_name = self.executed_by_display_name

        executed_operation_type_revision_id: None | str | Unset
        if isinstance(self.executed_operation_type_revision_id, Unset):
            executed_operation_type_revision_id = UNSET
        elif isinstance(self.executed_operation_type_revision_id, UUID):
            executed_operation_type_revision_id = str(self.executed_operation_type_revision_id)
        else:
            executed_operation_type_revision_id = self.executed_operation_type_revision_id

        execution_adapter: None | str | Unset
        if isinstance(self.execution_adapter, Unset):
            execution_adapter = UNSET
        else:
            execution_adapter = self.execution_adapter

        function_source_sha256: None | str | Unset
        if isinstance(self.function_source_sha256, Unset):
            function_source_sha256 = UNSET
        else:
            function_source_sha256 = self.function_source_sha256

        operation_display_name: None | str | Unset
        if isinstance(self.operation_display_name, Unset):
            operation_display_name = UNSET
        else:
            operation_display_name = self.operation_display_name

        operation_name: None | str | Unset
        if isinstance(self.operation_name, Unset):
            operation_name = UNSET
        else:
            operation_name = self.operation_name

        operation_type_revision_id: None | str | Unset
        if isinstance(self.operation_type_revision_id, Unset):
            operation_type_revision_id = UNSET
        elif isinstance(self.operation_type_revision_id, UUID):
            operation_type_revision_id = str(self.operation_type_revision_id)
        else:
            operation_type_revision_id = self.operation_type_revision_id

        output_reviewed_at: None | str | Unset
        if isinstance(self.output_reviewed_at, Unset):
            output_reviewed_at = UNSET
        elif isinstance(self.output_reviewed_at, datetime.datetime):
            output_reviewed_at = self.output_reviewed_at.isoformat()
        else:
            output_reviewed_at = self.output_reviewed_at

        output_reviewed_by: None | str | Unset
        if isinstance(self.output_reviewed_by, Unset):
            output_reviewed_by = UNSET
        elif isinstance(self.output_reviewed_by, UUID):
            output_reviewed_by = str(self.output_reviewed_by)
        else:
            output_reviewed_by = self.output_reviewed_by

        output_reviewed_by_display_name: None | str | Unset
        if isinstance(self.output_reviewed_by_display_name, Unset):
            output_reviewed_by_display_name = UNSET
        else:
            output_reviewed_by_display_name = self.output_reviewed_by_display_name

        parameter_schema: dict[str, Any] | Unset = UNSET
        if not isinstance(self.parameter_schema, Unset):
            parameter_schema = self.parameter_schema.to_dict()

        parameters_withheld = self.parameters_withheld

        policy_decision_withheld = self.policy_decision_withheld

        progress_detail: None | str | Unset
        if isinstance(self.progress_detail, Unset):
            progress_detail = UNSET
        else:
            progress_detail = self.progress_detail

        progress_detail_withheld = self.progress_detail_withheld

        progress_stage: None | str | Unset
        if isinstance(self.progress_stage, Unset):
            progress_stage = UNSET
        else:
            progress_stage = self.progress_stage

        progress_stages_completed = self.progress_stages_completed

        progress_status: None | str | Unset
        if isinstance(self.progress_status, Unset):
            progress_status = UNSET
        else:
            progress_status = self.progress_status

        proposed_by_display_name: None | str | Unset
        if isinstance(self.proposed_by_display_name, Unset):
            proposed_by_display_name = UNSET
        else:
            proposed_by_display_name = self.proposed_by_display_name

        result_withheld = self.result_withheld

        review_decisions: list[str] | Unset = UNSET
        if not isinstance(self.review_decisions, Unset):
            review_decisions = self.review_decisions

        review_version: None | str | Unset
        if isinstance(self.review_version, Unset):
            review_version = UNSET
        else:
            review_version = self.review_version

        run_deliverables: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.run_deliverables, Unset):
            run_deliverables = []
            for run_deliverables_item_data in self.run_deliverables:
                run_deliverables_item = run_deliverables_item_data.to_dict()
                run_deliverables.append(run_deliverables_item)

        source_refs_withheld = self.source_refs_withheld

        target_entity_name: None | str | Unset
        if isinstance(self.target_entity_name, Unset):
            target_entity_name = UNSET
        else:
            target_entity_name = self.target_entity_name

        tenant_id: None | str | Unset
        if isinstance(self.tenant_id, Unset):
            tenant_id = UNSET
        elif isinstance(self.tenant_id, UUID):
            tenant_id = str(self.tenant_id)
        else:
            tenant_id = self.tenant_id

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "approved_at": approved_at,
                "approved_by": approved_by,
                "cancel_requested_at": cancel_requested_at,
                "created_at": created_at,
                "error": error,
                "executed_at": executed_at,
                "executed_by": executed_by,
                "id": id,
                "managed_pipeline_run_id": managed_pipeline_run_id,
                "managed_pipeline_run_node_id": managed_pipeline_run_node_id,
                "operation_type_id": operation_type_id,
                "parameters": parameters,
                "policy_decision": policy_decision,
                "project_branch_id": project_branch_id,
                "project_id": project_id,
                "proposed_by": proposed_by,
                "proposed_by_kind": proposed_by_kind,
                "result": result,
                "source_refs": source_refs,
                "status": status,
                "target_entity_id": target_entity_id,
                "target_entity_ids": target_entity_ids,
                "updated_at": updated_at,
            }
        )
        if approved_by_display_name is not UNSET:
            field_dict["approved_by_display_name"] = approved_by_display_name
        if can_approve is not UNSET:
            field_dict["can_approve"] = can_approve
        if editable_fields is not UNSET:
            field_dict["editable_fields"] = editable_fields
        if effect_schema is not UNSET:
            field_dict["effect_schema"] = effect_schema
        if executed_by_display_name is not UNSET:
            field_dict["executed_by_display_name"] = executed_by_display_name
        if executed_operation_type_revision_id is not UNSET:
            field_dict["executed_operation_type_revision_id"] = executed_operation_type_revision_id
        if execution_adapter is not UNSET:
            field_dict["execution_adapter"] = execution_adapter
        if function_source_sha256 is not UNSET:
            field_dict["function_source_sha256"] = function_source_sha256
        if operation_display_name is not UNSET:
            field_dict["operation_display_name"] = operation_display_name
        if operation_name is not UNSET:
            field_dict["operation_name"] = operation_name
        if operation_type_revision_id is not UNSET:
            field_dict["operation_type_revision_id"] = operation_type_revision_id
        if output_reviewed_at is not UNSET:
            field_dict["output_reviewed_at"] = output_reviewed_at
        if output_reviewed_by is not UNSET:
            field_dict["output_reviewed_by"] = output_reviewed_by
        if output_reviewed_by_display_name is not UNSET:
            field_dict["output_reviewed_by_display_name"] = output_reviewed_by_display_name
        if parameter_schema is not UNSET:
            field_dict["parameter_schema"] = parameter_schema
        if parameters_withheld is not UNSET:
            field_dict["parameters_withheld"] = parameters_withheld
        if policy_decision_withheld is not UNSET:
            field_dict["policy_decision_withheld"] = policy_decision_withheld
        if progress_detail is not UNSET:
            field_dict["progress_detail"] = progress_detail
        if progress_detail_withheld is not UNSET:
            field_dict["progress_detail_withheld"] = progress_detail_withheld
        if progress_stage is not UNSET:
            field_dict["progress_stage"] = progress_stage
        if progress_stages_completed is not UNSET:
            field_dict["progress_stages_completed"] = progress_stages_completed
        if progress_status is not UNSET:
            field_dict["progress_status"] = progress_status
        if proposed_by_display_name is not UNSET:
            field_dict["proposed_by_display_name"] = proposed_by_display_name
        if result_withheld is not UNSET:
            field_dict["result_withheld"] = result_withheld
        if review_decisions is not UNSET:
            field_dict["review_decisions"] = review_decisions
        if review_version is not UNSET:
            field_dict["review_version"] = review_version
        if run_deliverables is not UNSET:
            field_dict["run_deliverables"] = run_deliverables
        if source_refs_withheld is not UNSET:
            field_dict["source_refs_withheld"] = source_refs_withheld
        if target_entity_name is not UNSET:
            field_dict["target_entity_name"] = target_entity_name
        if tenant_id is not UNSET:
            field_dict["tenant_id"] = tenant_id

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.editable_surface import EditableSurface  # noqa: PLC0415
        from ..models.operation_run_read_effect_schema import OperationRunReadEffectSchema  # noqa: PLC0415
        from ..models.operation_run_read_parameter_schema import OperationRunReadParameterSchema  # noqa: PLC0415
        from ..models.operation_run_read_parameters import OperationRunReadParameters  # noqa: PLC0415
        from ..models.operation_run_read_policy_decision import OperationRunReadPolicyDecision  # noqa: PLC0415
        from ..models.operation_run_read_result import OperationRunReadResult  # noqa: PLC0415
        from ..models.operation_run_read_source_refs_item import OperationRunReadSourceRefsItem  # noqa: PLC0415
        from ..models.run_file_deliverable import RunFileDeliverable  # noqa: PLC0415

        d = dict(src_dict)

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

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        def _parse_error(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        error = _parse_error(d.pop("error"))

        def _parse_executed_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                executed_at_type_0 = datetime.datetime.fromisoformat(data)

                return executed_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        executed_at = _parse_executed_at(d.pop("executed_at"))

        def _parse_executed_by(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                executed_by_type_0 = UUID(data)

                return executed_by_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        executed_by = _parse_executed_by(d.pop("executed_by"))

        id = UUID(d.pop("id"))

        def _parse_managed_pipeline_run_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                managed_pipeline_run_id_type_0 = UUID(data)

                return managed_pipeline_run_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        managed_pipeline_run_id = _parse_managed_pipeline_run_id(d.pop("managed_pipeline_run_id"))

        def _parse_managed_pipeline_run_node_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                managed_pipeline_run_node_id_type_0 = UUID(data)

                return managed_pipeline_run_node_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        managed_pipeline_run_node_id = _parse_managed_pipeline_run_node_id(d.pop("managed_pipeline_run_node_id"))

        operation_type_id = UUID(d.pop("operation_type_id"))

        parameters = OperationRunReadParameters.from_dict(d.pop("parameters"))

        policy_decision = OperationRunReadPolicyDecision.from_dict(d.pop("policy_decision"))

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

        def _parse_proposed_by(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                proposed_by_type_0 = UUID(data)

                return proposed_by_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        proposed_by = _parse_proposed_by(d.pop("proposed_by"))

        proposed_by_kind = d.pop("proposed_by_kind")

        result = OperationRunReadResult.from_dict(d.pop("result"))

        source_refs = []
        _source_refs = d.pop("source_refs")
        for source_refs_item_data in _source_refs:
            source_refs_item = OperationRunReadSourceRefsItem.from_dict(source_refs_item_data)

            source_refs.append(source_refs_item)

        status = d.pop("status")

        target_entity_id = UUID(d.pop("target_entity_id"))

        target_entity_ids = cast(list[str], d.pop("target_entity_ids"))

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        def _parse_approved_by_display_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        approved_by_display_name = _parse_approved_by_display_name(d.pop("approved_by_display_name", UNSET))

        def _parse_can_approve(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        can_approve = _parse_can_approve(d.pop("can_approve", UNSET))

        def _parse_editable_fields(data: object) -> EditableSurface | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                editable_fields_type_0 = EditableSurface.from_dict(data)

                return editable_fields_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(EditableSurface | None | Unset, data)

        editable_fields = _parse_editable_fields(d.pop("editable_fields", UNSET))

        _effect_schema = d.pop("effect_schema", UNSET)
        effect_schema: OperationRunReadEffectSchema | Unset
        if isinstance(_effect_schema, Unset):
            effect_schema = UNSET
        else:
            effect_schema = OperationRunReadEffectSchema.from_dict(_effect_schema)

        def _parse_executed_by_display_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        executed_by_display_name = _parse_executed_by_display_name(d.pop("executed_by_display_name", UNSET))

        def _parse_executed_operation_type_revision_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                executed_operation_type_revision_id_type_0 = UUID(data)

                return executed_operation_type_revision_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        executed_operation_type_revision_id = _parse_executed_operation_type_revision_id(
            d.pop("executed_operation_type_revision_id", UNSET)
        )

        def _parse_execution_adapter(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        execution_adapter = _parse_execution_adapter(d.pop("execution_adapter", UNSET))

        def _parse_function_source_sha256(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        function_source_sha256 = _parse_function_source_sha256(d.pop("function_source_sha256", UNSET))

        def _parse_operation_display_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        operation_display_name = _parse_operation_display_name(d.pop("operation_display_name", UNSET))

        def _parse_operation_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        operation_name = _parse_operation_name(d.pop("operation_name", UNSET))

        def _parse_operation_type_revision_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                operation_type_revision_id_type_0 = UUID(data)

                return operation_type_revision_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        operation_type_revision_id = _parse_operation_type_revision_id(d.pop("operation_type_revision_id", UNSET))

        def _parse_output_reviewed_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                output_reviewed_at_type_0 = datetime.datetime.fromisoformat(data)

                return output_reviewed_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        output_reviewed_at = _parse_output_reviewed_at(d.pop("output_reviewed_at", UNSET))

        def _parse_output_reviewed_by(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                output_reviewed_by_type_0 = UUID(data)

                return output_reviewed_by_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        output_reviewed_by = _parse_output_reviewed_by(d.pop("output_reviewed_by", UNSET))

        def _parse_output_reviewed_by_display_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        output_reviewed_by_display_name = _parse_output_reviewed_by_display_name(
            d.pop("output_reviewed_by_display_name", UNSET)
        )

        _parameter_schema = d.pop("parameter_schema", UNSET)
        parameter_schema: OperationRunReadParameterSchema | Unset
        if isinstance(_parameter_schema, Unset):
            parameter_schema = UNSET
        else:
            parameter_schema = OperationRunReadParameterSchema.from_dict(_parameter_schema)

        parameters_withheld = d.pop("parameters_withheld", UNSET)

        policy_decision_withheld = d.pop("policy_decision_withheld", UNSET)

        def _parse_progress_detail(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        progress_detail = _parse_progress_detail(d.pop("progress_detail", UNSET))

        progress_detail_withheld = d.pop("progress_detail_withheld", UNSET)

        def _parse_progress_stage(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        progress_stage = _parse_progress_stage(d.pop("progress_stage", UNSET))

        progress_stages_completed = d.pop("progress_stages_completed", UNSET)

        def _parse_progress_status(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        progress_status = _parse_progress_status(d.pop("progress_status", UNSET))

        def _parse_proposed_by_display_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        proposed_by_display_name = _parse_proposed_by_display_name(d.pop("proposed_by_display_name", UNSET))

        result_withheld = d.pop("result_withheld", UNSET)

        review_decisions = cast(list[str], d.pop("review_decisions", UNSET))

        def _parse_review_version(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        review_version = _parse_review_version(d.pop("review_version", UNSET))

        _run_deliverables = d.pop("run_deliverables", UNSET)
        run_deliverables: list[RunFileDeliverable] | Unset = UNSET
        if _run_deliverables is not UNSET:
            run_deliverables = []
            for run_deliverables_item_data in _run_deliverables:
                run_deliverables_item = RunFileDeliverable.from_dict(run_deliverables_item_data)

                run_deliverables.append(run_deliverables_item)

        source_refs_withheld = d.pop("source_refs_withheld", UNSET)

        def _parse_target_entity_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        target_entity_name = _parse_target_entity_name(d.pop("target_entity_name", UNSET))

        def _parse_tenant_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                tenant_id_type_0 = UUID(data)

                return tenant_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        tenant_id = _parse_tenant_id(d.pop("tenant_id", UNSET))

        operation_run_read = cls(
            approved_at=approved_at,
            approved_by=approved_by,
            cancel_requested_at=cancel_requested_at,
            created_at=created_at,
            error=error,
            executed_at=executed_at,
            executed_by=executed_by,
            id=id,
            managed_pipeline_run_id=managed_pipeline_run_id,
            managed_pipeline_run_node_id=managed_pipeline_run_node_id,
            operation_type_id=operation_type_id,
            parameters=parameters,
            policy_decision=policy_decision,
            project_branch_id=project_branch_id,
            project_id=project_id,
            proposed_by=proposed_by,
            proposed_by_kind=proposed_by_kind,
            result=result,
            source_refs=source_refs,
            status=status,
            target_entity_id=target_entity_id,
            target_entity_ids=target_entity_ids,
            updated_at=updated_at,
            approved_by_display_name=approved_by_display_name,
            can_approve=can_approve,
            editable_fields=editable_fields,
            effect_schema=effect_schema,
            executed_by_display_name=executed_by_display_name,
            executed_operation_type_revision_id=executed_operation_type_revision_id,
            execution_adapter=execution_adapter,
            function_source_sha256=function_source_sha256,
            operation_display_name=operation_display_name,
            operation_name=operation_name,
            operation_type_revision_id=operation_type_revision_id,
            output_reviewed_at=output_reviewed_at,
            output_reviewed_by=output_reviewed_by,
            output_reviewed_by_display_name=output_reviewed_by_display_name,
            parameter_schema=parameter_schema,
            parameters_withheld=parameters_withheld,
            policy_decision_withheld=policy_decision_withheld,
            progress_detail=progress_detail,
            progress_detail_withheld=progress_detail_withheld,
            progress_stage=progress_stage,
            progress_stages_completed=progress_stages_completed,
            progress_status=progress_status,
            proposed_by_display_name=proposed_by_display_name,
            result_withheld=result_withheld,
            review_decisions=review_decisions,
            review_version=review_version,
            run_deliverables=run_deliverables,
            source_refs_withheld=source_refs_withheld,
            target_entity_name=target_entity_name,
            tenant_id=tenant_id,
        )

        operation_run_read.additional_properties = d
        return operation_run_read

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
