from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.managed_pipeline_run_node_read import ManagedPipelineRunNodeRead
    from ..models.managed_pipeline_run_read_aggregate_counts import ManagedPipelineRunReadAggregateCounts
    from ..models.managed_pipeline_run_read_input_fingerprints import ManagedPipelineRunReadInputFingerprints
    from ..models.managed_pipeline_run_read_output_assets_item import ManagedPipelineRunReadOutputAssetsItem


T = TypeVar("T", bound="ManagedPipelineRunRead")


@_attrs_define
class ManagedPipelineRunRead:
    """
    Attributes:
        actor_id (None | UUID):
        aggregate_counts (ManagedPipelineRunReadAggregateCounts):
        completed_at (datetime.datetime | None):
        created_at (datetime.datetime):
        definition_id (UUID):
        definition_version (int):
        error_code (None | str): The fixable cause of a failed or blocked run, from its steps.
        id (UUID):
        input_fingerprints (ManagedPipelineRunReadInputFingerprints):
        output_assets (list[ManagedPipelineRunReadOutputAssetsItem]):
        project_branch_id (None | UUID):
        project_id (UUID):
        run_key (str):
        service_identity (None | str):
        started_at (datetime.datetime | None):
        status (str):
        tenant_id (None | UUID):
        terminal_error_summary (None | str):
        trigger_id (None | UUID):
        trigger_reason (str):
        updated_at (datetime.datetime):
        content_withheld (bool | Unset):  Default: False.
        content_withheld_reason (None | str | Unset):
        details_loaded (bool | Unset):  Default: True.
        nodes (list[ManagedPipelineRunNodeRead] | Unset):
    """

    actor_id: None | UUID
    aggregate_counts: ManagedPipelineRunReadAggregateCounts
    completed_at: datetime.datetime | None
    created_at: datetime.datetime
    definition_id: UUID
    definition_version: int
    error_code: None | str
    id: UUID
    input_fingerprints: ManagedPipelineRunReadInputFingerprints
    output_assets: list[ManagedPipelineRunReadOutputAssetsItem]
    project_branch_id: None | UUID
    project_id: UUID
    run_key: str
    service_identity: None | str
    started_at: datetime.datetime | None
    status: str
    tenant_id: None | UUID
    terminal_error_summary: None | str
    trigger_id: None | UUID
    trigger_reason: str
    updated_at: datetime.datetime
    content_withheld: bool | Unset = False
    content_withheld_reason: None | str | Unset = UNSET
    details_loaded: bool | Unset = True
    nodes: list[ManagedPipelineRunNodeRead] | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        actor_id: None | str
        if isinstance(self.actor_id, UUID):
            actor_id = str(self.actor_id)
        else:
            actor_id = self.actor_id

        aggregate_counts = self.aggregate_counts.to_dict()

        completed_at: None | str
        if isinstance(self.completed_at, datetime.datetime):
            completed_at = self.completed_at.isoformat()
        else:
            completed_at = self.completed_at

        created_at = self.created_at.isoformat()

        definition_id = str(self.definition_id)

        definition_version = self.definition_version

        error_code: None | str
        error_code = self.error_code

        id = str(self.id)

        input_fingerprints = self.input_fingerprints.to_dict()

        output_assets = []
        for output_assets_item_data in self.output_assets:
            output_assets_item = output_assets_item_data.to_dict()
            output_assets.append(output_assets_item)

        project_branch_id: None | str
        if isinstance(self.project_branch_id, UUID):
            project_branch_id = str(self.project_branch_id)
        else:
            project_branch_id = self.project_branch_id

        project_id = str(self.project_id)

        run_key = self.run_key

        service_identity: None | str
        service_identity = self.service_identity

        started_at: None | str
        if isinstance(self.started_at, datetime.datetime):
            started_at = self.started_at.isoformat()
        else:
            started_at = self.started_at

        status = self.status

        tenant_id: None | str
        if isinstance(self.tenant_id, UUID):
            tenant_id = str(self.tenant_id)
        else:
            tenant_id = self.tenant_id

        terminal_error_summary: None | str
        terminal_error_summary = self.terminal_error_summary

        trigger_id: None | str
        if isinstance(self.trigger_id, UUID):
            trigger_id = str(self.trigger_id)
        else:
            trigger_id = self.trigger_id

        trigger_reason = self.trigger_reason

        updated_at = self.updated_at.isoformat()

        content_withheld = self.content_withheld

        content_withheld_reason: None | str | Unset
        if isinstance(self.content_withheld_reason, Unset):
            content_withheld_reason = UNSET
        else:
            content_withheld_reason = self.content_withheld_reason

        details_loaded = self.details_loaded

        nodes: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.nodes, Unset):
            nodes = []
            for nodes_item_data in self.nodes:
                nodes_item = nodes_item_data.to_dict()
                nodes.append(nodes_item)

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "actor_id": actor_id,
                "aggregate_counts": aggregate_counts,
                "completed_at": completed_at,
                "created_at": created_at,
                "definition_id": definition_id,
                "definition_version": definition_version,
                "error_code": error_code,
                "id": id,
                "input_fingerprints": input_fingerprints,
                "output_assets": output_assets,
                "project_branch_id": project_branch_id,
                "project_id": project_id,
                "run_key": run_key,
                "service_identity": service_identity,
                "started_at": started_at,
                "status": status,
                "tenant_id": tenant_id,
                "terminal_error_summary": terminal_error_summary,
                "trigger_id": trigger_id,
                "trigger_reason": trigger_reason,
                "updated_at": updated_at,
            }
        )
        if content_withheld is not UNSET:
            field_dict["content_withheld"] = content_withheld
        if content_withheld_reason is not UNSET:
            field_dict["content_withheld_reason"] = content_withheld_reason
        if details_loaded is not UNSET:
            field_dict["details_loaded"] = details_loaded
        if nodes is not UNSET:
            field_dict["nodes"] = nodes

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.managed_pipeline_run_node_read import ManagedPipelineRunNodeRead  # noqa: PLC0415
        from ..models.managed_pipeline_run_read_aggregate_counts import ManagedPipelineRunReadAggregateCounts  # noqa: PLC0415
        from ..models.managed_pipeline_run_read_input_fingerprints import ManagedPipelineRunReadInputFingerprints  # noqa: PLC0415
        from ..models.managed_pipeline_run_read_output_assets_item import ManagedPipelineRunReadOutputAssetsItem  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_actor_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                actor_id_type_0 = UUID(data)

                return actor_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        actor_id = _parse_actor_id(d.pop("actor_id"))

        aggregate_counts = ManagedPipelineRunReadAggregateCounts.from_dict(d.pop("aggregate_counts"))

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

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        definition_id = UUID(d.pop("definition_id"))

        definition_version = d.pop("definition_version")

        def _parse_error_code(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        error_code = _parse_error_code(d.pop("error_code"))

        id = UUID(d.pop("id"))

        input_fingerprints = ManagedPipelineRunReadInputFingerprints.from_dict(d.pop("input_fingerprints"))

        output_assets = []
        _output_assets = d.pop("output_assets")
        for output_assets_item_data in _output_assets:
            output_assets_item = ManagedPipelineRunReadOutputAssetsItem.from_dict(output_assets_item_data)

            output_assets.append(output_assets_item)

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

        run_key = d.pop("run_key")

        def _parse_service_identity(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        service_identity = _parse_service_identity(d.pop("service_identity"))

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

        def _parse_tenant_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                tenant_id_type_0 = UUID(data)

                return tenant_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        tenant_id = _parse_tenant_id(d.pop("tenant_id"))

        def _parse_terminal_error_summary(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        terminal_error_summary = _parse_terminal_error_summary(d.pop("terminal_error_summary"))

        def _parse_trigger_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                trigger_id_type_0 = UUID(data)

                return trigger_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        trigger_id = _parse_trigger_id(d.pop("trigger_id"))

        trigger_reason = d.pop("trigger_reason")

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        content_withheld = d.pop("content_withheld", UNSET)

        def _parse_content_withheld_reason(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        content_withheld_reason = _parse_content_withheld_reason(d.pop("content_withheld_reason", UNSET))

        details_loaded = d.pop("details_loaded", UNSET)

        _nodes = d.pop("nodes", UNSET)
        nodes: list[ManagedPipelineRunNodeRead] | Unset = UNSET
        if _nodes is not UNSET:
            nodes = []
            for nodes_item_data in _nodes:
                nodes_item = ManagedPipelineRunNodeRead.from_dict(nodes_item_data)

                nodes.append(nodes_item)

        managed_pipeline_run_read = cls(
            actor_id=actor_id,
            aggregate_counts=aggregate_counts,
            completed_at=completed_at,
            created_at=created_at,
            definition_id=definition_id,
            definition_version=definition_version,
            error_code=error_code,
            id=id,
            input_fingerprints=input_fingerprints,
            output_assets=output_assets,
            project_branch_id=project_branch_id,
            project_id=project_id,
            run_key=run_key,
            service_identity=service_identity,
            started_at=started_at,
            status=status,
            tenant_id=tenant_id,
            terminal_error_summary=terminal_error_summary,
            trigger_id=trigger_id,
            trigger_reason=trigger_reason,
            updated_at=updated_at,
            content_withheld=content_withheld,
            content_withheld_reason=content_withheld_reason,
            details_loaded=details_loaded,
            nodes=nodes,
        )

        managed_pipeline_run_read.additional_properties = d
        return managed_pipeline_run_read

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
