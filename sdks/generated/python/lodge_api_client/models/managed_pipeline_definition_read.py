from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.managed_pipeline_definition_read_freshness_policy import ManagedPipelineDefinitionReadFreshnessPolicy
    from ..models.managed_pipeline_definition_read_retry_policy import ManagedPipelineDefinitionReadRetryPolicy
    from ..models.managed_pipeline_definition_read_test_scenarios_item import (
        ManagedPipelineDefinitionReadTestScenariosItem,
    )
    from ..models.managed_pipeline_node_read import ManagedPipelineNodeRead
    from ..models.managed_pipeline_trigger_read import ManagedPipelineTriggerRead


T = TypeVar("T", bound="ManagedPipelineDefinitionRead")


@_attrs_define
class ManagedPipelineDefinitionRead:
    """
    Attributes:
        active_version (int):
        archived_at (datetime.datetime | None):
        created_at (datetime.datetime):
        created_by (None | UUID):
        description (None | str):
        freshness_policy (ManagedPipelineDefinitionReadFreshnessPolicy):
        id (UUID):
        name (str):
        owner_id (None | UUID):
        project_id (UUID):
        retry_policy (ManagedPipelineDefinitionReadRetryPolicy):
        tenant_id (None | UUID):
        test_scenarios (list[ManagedPipelineDefinitionReadTestScenariosItem]):
        triggers_enabled (bool):
        updated_at (datetime.datetime):
        updated_by (None | UUID):
        workspace_kind (None | str):
        nodes (list[ManagedPipelineNodeRead] | Unset):
        output_folder_id (None | Unset | UUID):
        triggers (list[ManagedPipelineTriggerRead] | Unset):
    """

    active_version: int
    archived_at: datetime.datetime | None
    created_at: datetime.datetime
    created_by: None | UUID
    description: None | str
    freshness_policy: ManagedPipelineDefinitionReadFreshnessPolicy
    id: UUID
    name: str
    owner_id: None | UUID
    project_id: UUID
    retry_policy: ManagedPipelineDefinitionReadRetryPolicy
    tenant_id: None | UUID
    test_scenarios: list[ManagedPipelineDefinitionReadTestScenariosItem]
    triggers_enabled: bool
    updated_at: datetime.datetime
    updated_by: None | UUID
    workspace_kind: None | str
    nodes: list[ManagedPipelineNodeRead] | Unset = UNSET
    output_folder_id: None | Unset | UUID = UNSET
    triggers: list[ManagedPipelineTriggerRead] | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        active_version = self.active_version

        archived_at: None | str
        if isinstance(self.archived_at, datetime.datetime):
            archived_at = self.archived_at.isoformat()
        else:
            archived_at = self.archived_at

        created_at = self.created_at.isoformat()

        created_by: None | str
        if isinstance(self.created_by, UUID):
            created_by = str(self.created_by)
        else:
            created_by = self.created_by

        description: None | str
        description = self.description

        freshness_policy = self.freshness_policy.to_dict()

        id = str(self.id)

        name = self.name

        owner_id: None | str
        if isinstance(self.owner_id, UUID):
            owner_id = str(self.owner_id)
        else:
            owner_id = self.owner_id

        project_id = str(self.project_id)

        retry_policy = self.retry_policy.to_dict()

        tenant_id: None | str
        if isinstance(self.tenant_id, UUID):
            tenant_id = str(self.tenant_id)
        else:
            tenant_id = self.tenant_id

        test_scenarios = []
        for test_scenarios_item_data in self.test_scenarios:
            test_scenarios_item = test_scenarios_item_data.to_dict()
            test_scenarios.append(test_scenarios_item)

        triggers_enabled = self.triggers_enabled

        updated_at = self.updated_at.isoformat()

        updated_by: None | str
        if isinstance(self.updated_by, UUID):
            updated_by = str(self.updated_by)
        else:
            updated_by = self.updated_by

        workspace_kind: None | str
        workspace_kind = self.workspace_kind

        nodes: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.nodes, Unset):
            nodes = []
            for nodes_item_data in self.nodes:
                nodes_item = nodes_item_data.to_dict()
                nodes.append(nodes_item)

        output_folder_id: None | str | Unset
        if isinstance(self.output_folder_id, Unset):
            output_folder_id = UNSET
        elif isinstance(self.output_folder_id, UUID):
            output_folder_id = str(self.output_folder_id)
        else:
            output_folder_id = self.output_folder_id

        triggers: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.triggers, Unset):
            triggers = []
            for triggers_item_data in self.triggers:
                triggers_item = triggers_item_data.to_dict()
                triggers.append(triggers_item)

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "active_version": active_version,
                "archived_at": archived_at,
                "created_at": created_at,
                "created_by": created_by,
                "description": description,
                "freshness_policy": freshness_policy,
                "id": id,
                "name": name,
                "owner_id": owner_id,
                "project_id": project_id,
                "retry_policy": retry_policy,
                "tenant_id": tenant_id,
                "test_scenarios": test_scenarios,
                "triggers_enabled": triggers_enabled,
                "updated_at": updated_at,
                "updated_by": updated_by,
                "workspace_kind": workspace_kind,
            }
        )
        if nodes is not UNSET:
            field_dict["nodes"] = nodes
        if output_folder_id is not UNSET:
            field_dict["output_folder_id"] = output_folder_id
        if triggers is not UNSET:
            field_dict["triggers"] = triggers

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.managed_pipeline_definition_read_freshness_policy import (
            ManagedPipelineDefinitionReadFreshnessPolicy,  # noqa: PLC0415
        )
        from ..models.managed_pipeline_definition_read_retry_policy import ManagedPipelineDefinitionReadRetryPolicy  # noqa: PLC0415
        from ..models.managed_pipeline_definition_read_test_scenarios_item import (
            ManagedPipelineDefinitionReadTestScenariosItem,  # noqa: PLC0415
        )
        from ..models.managed_pipeline_node_read import ManagedPipelineNodeRead  # noqa: PLC0415
        from ..models.managed_pipeline_trigger_read import ManagedPipelineTriggerRead  # noqa: PLC0415

        d = dict(src_dict)
        active_version = d.pop("active_version")

        def _parse_archived_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                archived_at_type_0 = datetime.datetime.fromisoformat(data)

                return archived_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        archived_at = _parse_archived_at(d.pop("archived_at"))

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        def _parse_created_by(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                created_by_type_0 = UUID(data)

                return created_by_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        created_by = _parse_created_by(d.pop("created_by"))

        def _parse_description(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        description = _parse_description(d.pop("description"))

        freshness_policy = ManagedPipelineDefinitionReadFreshnessPolicy.from_dict(d.pop("freshness_policy"))

        id = UUID(d.pop("id"))

        name = d.pop("name")

        def _parse_owner_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                owner_id_type_0 = UUID(data)

                return owner_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        owner_id = _parse_owner_id(d.pop("owner_id"))

        project_id = UUID(d.pop("project_id"))

        retry_policy = ManagedPipelineDefinitionReadRetryPolicy.from_dict(d.pop("retry_policy"))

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

        test_scenarios = []
        _test_scenarios = d.pop("test_scenarios")
        for test_scenarios_item_data in _test_scenarios:
            test_scenarios_item = ManagedPipelineDefinitionReadTestScenariosItem.from_dict(test_scenarios_item_data)

            test_scenarios.append(test_scenarios_item)

        triggers_enabled = d.pop("triggers_enabled")

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        def _parse_updated_by(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                updated_by_type_0 = UUID(data)

                return updated_by_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        updated_by = _parse_updated_by(d.pop("updated_by"))

        def _parse_workspace_kind(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        workspace_kind = _parse_workspace_kind(d.pop("workspace_kind"))

        _nodes = d.pop("nodes", UNSET)
        nodes: list[ManagedPipelineNodeRead] | Unset = UNSET
        if _nodes is not UNSET:
            nodes = []
            for nodes_item_data in _nodes:
                nodes_item = ManagedPipelineNodeRead.from_dict(nodes_item_data)

                nodes.append(nodes_item)

        def _parse_output_folder_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                output_folder_id_type_0 = UUID(data)

                return output_folder_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        output_folder_id = _parse_output_folder_id(d.pop("output_folder_id", UNSET))

        _triggers = d.pop("triggers", UNSET)
        triggers: list[ManagedPipelineTriggerRead] | Unset = UNSET
        if _triggers is not UNSET:
            triggers = []
            for triggers_item_data in _triggers:
                triggers_item = ManagedPipelineTriggerRead.from_dict(triggers_item_data)

                triggers.append(triggers_item)

        managed_pipeline_definition_read = cls(
            active_version=active_version,
            archived_at=archived_at,
            created_at=created_at,
            created_by=created_by,
            description=description,
            freshness_policy=freshness_policy,
            id=id,
            name=name,
            owner_id=owner_id,
            project_id=project_id,
            retry_policy=retry_policy,
            tenant_id=tenant_id,
            test_scenarios=test_scenarios,
            triggers_enabled=triggers_enabled,
            updated_at=updated_at,
            updated_by=updated_by,
            workspace_kind=workspace_kind,
            nodes=nodes,
            output_folder_id=output_folder_id,
            triggers=triggers,
        )

        managed_pipeline_definition_read.additional_properties = d
        return managed_pipeline_definition_read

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
