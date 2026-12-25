from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.managed_pipeline_definition_update_freshness_policy_type_0 import (
        ManagedPipelineDefinitionUpdateFreshnessPolicyType0,
    )
    from ..models.managed_pipeline_definition_update_retry_policy_type_0 import (
        ManagedPipelineDefinitionUpdateRetryPolicyType0,
    )
    from ..models.managed_pipeline_definition_update_test_scenarios_type_0_item import (
        ManagedPipelineDefinitionUpdateTestScenariosType0Item,
    )
    from ..models.managed_pipeline_node_spec import ManagedPipelineNodeSpec
    from ..models.managed_pipeline_trigger_spec import ManagedPipelineTriggerSpec


T = TypeVar("T", bound="ManagedPipelineDefinitionUpdate")


@_attrs_define
class ManagedPipelineDefinitionUpdate:
    """
    Attributes:
        description (None | str | Unset):
        freshness_policy (ManagedPipelineDefinitionUpdateFreshnessPolicyType0 | None | Unset):
        name (None | str | Unset):
        nodes (list[ManagedPipelineNodeSpec] | None | Unset):
        output_folder_id (None | Unset | UUID):
        owner_id (None | Unset | UUID):
        retry_policy (ManagedPipelineDefinitionUpdateRetryPolicyType0 | None | Unset):
        test_scenarios (list[ManagedPipelineDefinitionUpdateTestScenariosType0Item] | None | Unset):
        triggers (list[ManagedPipelineTriggerSpec] | None | Unset):
        workspace_kind (None | str | Unset):
    """

    description: None | str | Unset = UNSET
    freshness_policy: ManagedPipelineDefinitionUpdateFreshnessPolicyType0 | None | Unset = UNSET
    name: None | str | Unset = UNSET
    nodes: list[ManagedPipelineNodeSpec] | None | Unset = UNSET
    output_folder_id: None | Unset | UUID = UNSET
    owner_id: None | Unset | UUID = UNSET
    retry_policy: ManagedPipelineDefinitionUpdateRetryPolicyType0 | None | Unset = UNSET
    test_scenarios: list[ManagedPipelineDefinitionUpdateTestScenariosType0Item] | None | Unset = UNSET
    triggers: list[ManagedPipelineTriggerSpec] | None | Unset = UNSET
    workspace_kind: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.managed_pipeline_definition_update_freshness_policy_type_0 import (
            ManagedPipelineDefinitionUpdateFreshnessPolicyType0,  # noqa: PLC0415
        )
        from ..models.managed_pipeline_definition_update_retry_policy_type_0 import (
            ManagedPipelineDefinitionUpdateRetryPolicyType0,  # noqa: PLC0415
        )

        description: None | str | Unset
        if isinstance(self.description, Unset):
            description = UNSET
        else:
            description = self.description

        freshness_policy: dict[str, Any] | None | Unset
        if isinstance(self.freshness_policy, Unset):
            freshness_policy = UNSET
        elif isinstance(self.freshness_policy, ManagedPipelineDefinitionUpdateFreshnessPolicyType0):
            freshness_policy = self.freshness_policy.to_dict()
        else:
            freshness_policy = self.freshness_policy

        name: None | str | Unset
        if isinstance(self.name, Unset):
            name = UNSET
        else:
            name = self.name

        nodes: list[dict[str, Any]] | None | Unset
        if isinstance(self.nodes, Unset):
            nodes = UNSET
        elif isinstance(self.nodes, list):
            nodes = []
            for nodes_type_0_item_data in self.nodes:
                nodes_type_0_item = nodes_type_0_item_data.to_dict()
                nodes.append(nodes_type_0_item)

        else:
            nodes = self.nodes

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

        retry_policy: dict[str, Any] | None | Unset
        if isinstance(self.retry_policy, Unset):
            retry_policy = UNSET
        elif isinstance(self.retry_policy, ManagedPipelineDefinitionUpdateRetryPolicyType0):
            retry_policy = self.retry_policy.to_dict()
        else:
            retry_policy = self.retry_policy

        test_scenarios: list[dict[str, Any]] | None | Unset
        if isinstance(self.test_scenarios, Unset):
            test_scenarios = UNSET
        elif isinstance(self.test_scenarios, list):
            test_scenarios = []
            for test_scenarios_type_0_item_data in self.test_scenarios:
                test_scenarios_type_0_item = test_scenarios_type_0_item_data.to_dict()
                test_scenarios.append(test_scenarios_type_0_item)

        else:
            test_scenarios = self.test_scenarios

        triggers: list[dict[str, Any]] | None | Unset
        if isinstance(self.triggers, Unset):
            triggers = UNSET
        elif isinstance(self.triggers, list):
            triggers = []
            for triggers_type_0_item_data in self.triggers:
                triggers_type_0_item = triggers_type_0_item_data.to_dict()
                triggers.append(triggers_type_0_item)

        else:
            triggers = self.triggers

        workspace_kind: None | str | Unset
        if isinstance(self.workspace_kind, Unset):
            workspace_kind = UNSET
        else:
            workspace_kind = self.workspace_kind

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if description is not UNSET:
            field_dict["description"] = description
        if freshness_policy is not UNSET:
            field_dict["freshness_policy"] = freshness_policy
        if name is not UNSET:
            field_dict["name"] = name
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
        if workspace_kind is not UNSET:
            field_dict["workspace_kind"] = workspace_kind

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.managed_pipeline_definition_update_freshness_policy_type_0 import (
            ManagedPipelineDefinitionUpdateFreshnessPolicyType0,  # noqa: PLC0415
        )
        from ..models.managed_pipeline_definition_update_retry_policy_type_0 import (
            ManagedPipelineDefinitionUpdateRetryPolicyType0,  # noqa: PLC0415
        )
        from ..models.managed_pipeline_definition_update_test_scenarios_type_0_item import (
            ManagedPipelineDefinitionUpdateTestScenariosType0Item,  # noqa: PLC0415
        )
        from ..models.managed_pipeline_node_spec import ManagedPipelineNodeSpec  # noqa: PLC0415
        from ..models.managed_pipeline_trigger_spec import ManagedPipelineTriggerSpec  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_description(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        description = _parse_description(d.pop("description", UNSET))

        def _parse_freshness_policy(data: object) -> ManagedPipelineDefinitionUpdateFreshnessPolicyType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                freshness_policy_type_0 = ManagedPipelineDefinitionUpdateFreshnessPolicyType0.from_dict(data)

                return freshness_policy_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(ManagedPipelineDefinitionUpdateFreshnessPolicyType0 | None | Unset, data)

        freshness_policy = _parse_freshness_policy(d.pop("freshness_policy", UNSET))

        def _parse_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        name = _parse_name(d.pop("name", UNSET))

        def _parse_nodes(data: object) -> list[ManagedPipelineNodeSpec] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                nodes_type_0 = []
                _nodes_type_0 = data
                for nodes_type_0_item_data in _nodes_type_0:
                    nodes_type_0_item = ManagedPipelineNodeSpec.from_dict(nodes_type_0_item_data)

                    nodes_type_0.append(nodes_type_0_item)

                return nodes_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[ManagedPipelineNodeSpec] | None | Unset, data)

        nodes = _parse_nodes(d.pop("nodes", UNSET))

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

        def _parse_retry_policy(data: object) -> ManagedPipelineDefinitionUpdateRetryPolicyType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                retry_policy_type_0 = ManagedPipelineDefinitionUpdateRetryPolicyType0.from_dict(data)

                return retry_policy_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(ManagedPipelineDefinitionUpdateRetryPolicyType0 | None | Unset, data)

        retry_policy = _parse_retry_policy(d.pop("retry_policy", UNSET))

        def _parse_test_scenarios(
            data: object,
        ) -> list[ManagedPipelineDefinitionUpdateTestScenariosType0Item] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                test_scenarios_type_0 = []
                _test_scenarios_type_0 = data
                for test_scenarios_type_0_item_data in _test_scenarios_type_0:
                    test_scenarios_type_0_item = ManagedPipelineDefinitionUpdateTestScenariosType0Item.from_dict(
                        test_scenarios_type_0_item_data
                    )

                    test_scenarios_type_0.append(test_scenarios_type_0_item)

                return test_scenarios_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[ManagedPipelineDefinitionUpdateTestScenariosType0Item] | None | Unset, data)

        test_scenarios = _parse_test_scenarios(d.pop("test_scenarios", UNSET))

        def _parse_triggers(data: object) -> list[ManagedPipelineTriggerSpec] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                triggers_type_0 = []
                _triggers_type_0 = data
                for triggers_type_0_item_data in _triggers_type_0:
                    triggers_type_0_item = ManagedPipelineTriggerSpec.from_dict(triggers_type_0_item_data)

                    triggers_type_0.append(triggers_type_0_item)

                return triggers_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[ManagedPipelineTriggerSpec] | None | Unset, data)

        triggers = _parse_triggers(d.pop("triggers", UNSET))

        def _parse_workspace_kind(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        workspace_kind = _parse_workspace_kind(d.pop("workspace_kind", UNSET))

        managed_pipeline_definition_update = cls(
            description=description,
            freshness_policy=freshness_policy,
            name=name,
            nodes=nodes,
            output_folder_id=output_folder_id,
            owner_id=owner_id,
            retry_policy=retry_policy,
            test_scenarios=test_scenarios,
            triggers=triggers,
            workspace_kind=workspace_kind,
        )

        managed_pipeline_definition_update.additional_properties = d
        return managed_pipeline_definition_update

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
