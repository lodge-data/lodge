from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.managed_pipeline_definition_create_freshness_policy import (
        ManagedPipelineDefinitionCreateFreshnessPolicy,
    )
    from ..models.managed_pipeline_definition_create_retry_policy import ManagedPipelineDefinitionCreateRetryPolicy
    from ..models.managed_pipeline_definition_create_test_scenarios_item import (
        ManagedPipelineDefinitionCreateTestScenariosItem,
    )
    from ..models.managed_pipeline_node_spec import ManagedPipelineNodeSpec
    from ..models.managed_pipeline_trigger_spec import ManagedPipelineTriggerSpec


T = TypeVar("T", bound="ManagedPipelineDefinitionCreate")


@_attrs_define
class ManagedPipelineDefinitionCreate:
    """
    Attributes:
        name (str):
        project_id (UUID):
        description (None | str | Unset):
        freshness_policy (ManagedPipelineDefinitionCreateFreshnessPolicy | Unset):
        nodes (list[ManagedPipelineNodeSpec] | Unset):
        output_folder_id (None | Unset | UUID):
        owner_id (None | Unset | UUID):
        retry_policy (ManagedPipelineDefinitionCreateRetryPolicy | Unset):
        test_scenarios (list[ManagedPipelineDefinitionCreateTestScenariosItem] | Unset):
        triggers (list[ManagedPipelineTriggerSpec] | Unset):
        triggers_enabled (bool | Unset):  Default: True.
        workspace_kind (None | str | Unset):
    """

    name: str
    project_id: UUID
    description: None | str | Unset = UNSET
    freshness_policy: ManagedPipelineDefinitionCreateFreshnessPolicy | Unset = UNSET
    nodes: list[ManagedPipelineNodeSpec] | Unset = UNSET
    output_folder_id: None | Unset | UUID = UNSET
    owner_id: None | Unset | UUID = UNSET
    retry_policy: ManagedPipelineDefinitionCreateRetryPolicy | Unset = UNSET
    test_scenarios: list[ManagedPipelineDefinitionCreateTestScenariosItem] | Unset = UNSET
    triggers: list[ManagedPipelineTriggerSpec] | Unset = UNSET
    triggers_enabled: bool | Unset = True
    workspace_kind: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        name = self.name

        project_id = str(self.project_id)

        description: None | str | Unset
        if isinstance(self.description, Unset):
            description = UNSET
        else:
            description = self.description

        freshness_policy: dict[str, Any] | Unset = UNSET
        if not isinstance(self.freshness_policy, Unset):
            freshness_policy = self.freshness_policy.to_dict()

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

        owner_id: None | str | Unset
        if isinstance(self.owner_id, Unset):
            owner_id = UNSET
        elif isinstance(self.owner_id, UUID):
            owner_id = str(self.owner_id)
        else:
            owner_id = self.owner_id

        retry_policy: dict[str, Any] | Unset = UNSET
        if not isinstance(self.retry_policy, Unset):
            retry_policy = self.retry_policy.to_dict()

        test_scenarios: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.test_scenarios, Unset):
            test_scenarios = []
            for test_scenarios_item_data in self.test_scenarios:
                test_scenarios_item = test_scenarios_item_data.to_dict()
                test_scenarios.append(test_scenarios_item)

        triggers: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.triggers, Unset):
            triggers = []
            for triggers_item_data in self.triggers:
                triggers_item = triggers_item_data.to_dict()
                triggers.append(triggers_item)

        triggers_enabled = self.triggers_enabled

        workspace_kind: None | str | Unset
        if isinstance(self.workspace_kind, Unset):
            workspace_kind = UNSET
        else:
            workspace_kind = self.workspace_kind

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "name": name,
                "project_id": project_id,
            }
        )
        if description is not UNSET:
            field_dict["description"] = description
        if freshness_policy is not UNSET:
            field_dict["freshness_policy"] = freshness_policy
        if nodes is not UNSET:
            field_dict["nodes"] = nodes
        if output_folder_id is not UNSET:
            field_dict["output_folder_id"] = output_folder_id
        if owner_id is not UNSET:
            field_dict["owner_id"] = owner_id
        if retry_policy is not UNSET:
            field_dict["retry_policy"] = retry_policy
        if test_scenarios is not UNSET:
            field_dict["test_scenarios"] = test_scenarios
        if triggers is not UNSET:
            field_dict["triggers"] = triggers
        if triggers_enabled is not UNSET:
            field_dict["triggers_enabled"] = triggers_enabled
        if workspace_kind is not UNSET:
            field_dict["workspace_kind"] = workspace_kind

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.managed_pipeline_definition_create_freshness_policy import (
            ManagedPipelineDefinitionCreateFreshnessPolicy,  # noqa: PLC0415
        )
        from ..models.managed_pipeline_definition_create_retry_policy import ManagedPipelineDefinitionCreateRetryPolicy  # noqa: PLC0415
        from ..models.managed_pipeline_definition_create_test_scenarios_item import (
            ManagedPipelineDefinitionCreateTestScenariosItem,  # noqa: PLC0415
        )
        from ..models.managed_pipeline_node_spec import ManagedPipelineNodeSpec  # noqa: PLC0415
        from ..models.managed_pipeline_trigger_spec import ManagedPipelineTriggerSpec  # noqa: PLC0415

        d = dict(src_dict)
        name = d.pop("name")

        project_id = UUID(d.pop("project_id"))

        def _parse_description(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        description = _parse_description(d.pop("description", UNSET))

        _freshness_policy = d.pop("freshness_policy", UNSET)
        freshness_policy: ManagedPipelineDefinitionCreateFreshnessPolicy | Unset
        if isinstance(_freshness_policy, Unset):
            freshness_policy = UNSET
        else:
            freshness_policy = ManagedPipelineDefinitionCreateFreshnessPolicy.from_dict(_freshness_policy)

        _nodes = d.pop("nodes", UNSET)
        nodes: list[ManagedPipelineNodeSpec] | Unset = UNSET
        if _nodes is not UNSET:
            nodes = []
            for nodes_item_data in _nodes:
                nodes_item = ManagedPipelineNodeSpec.from_dict(nodes_item_data)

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

        def _parse_owner_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                owner_id_type_0 = UUID(data)

                return owner_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        owner_id = _parse_owner_id(d.pop("owner_id", UNSET))

        _retry_policy = d.pop("retry_policy", UNSET)
        retry_policy: ManagedPipelineDefinitionCreateRetryPolicy | Unset
        if isinstance(_retry_policy, Unset):
            retry_policy = UNSET
        else:
            retry_policy = ManagedPipelineDefinitionCreateRetryPolicy.from_dict(_retry_policy)

        _test_scenarios = d.pop("test_scenarios", UNSET)
        test_scenarios: list[ManagedPipelineDefinitionCreateTestScenariosItem] | Unset = UNSET
        if _test_scenarios is not UNSET:
            test_scenarios = []
            for test_scenarios_item_data in _test_scenarios:
                test_scenarios_item = ManagedPipelineDefinitionCreateTestScenariosItem.from_dict(
                    test_scenarios_item_data
                )

                test_scenarios.append(test_scenarios_item)

        _triggers = d.pop("triggers", UNSET)
        triggers: list[ManagedPipelineTriggerSpec] | Unset = UNSET
        if _triggers is not UNSET:
            triggers = []
            for triggers_item_data in _triggers:
                triggers_item = ManagedPipelineTriggerSpec.from_dict(triggers_item_data)

                triggers.append(triggers_item)

        triggers_enabled = d.pop("triggers_enabled", UNSET)

        def _parse_workspace_kind(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        workspace_kind = _parse_workspace_kind(d.pop("workspace_kind", UNSET))

        managed_pipeline_definition_create = cls(
            name=name,
            project_id=project_id,
            description=description,
            freshness_policy=freshness_policy,
            nodes=nodes,
            output_folder_id=output_folder_id,
            owner_id=owner_id,
            retry_policy=retry_policy,
            test_scenarios=test_scenarios,
            triggers=triggers,
            triggers_enabled=triggers_enabled,
            workspace_kind=workspace_kind,
        )

        managed_pipeline_definition_create.additional_properties = d
        return managed_pipeline_definition_create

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
