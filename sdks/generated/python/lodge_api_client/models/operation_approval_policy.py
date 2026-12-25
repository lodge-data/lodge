from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.operation_approval_policy_required_role_type_0 import OperationApprovalPolicyRequiredRoleType0
from ..models.operation_approval_policy_review_decisions_type_0_item import (
    OperationApprovalPolicyReviewDecisionsType0Item,
)
from ..types import UNSET, Unset

T = TypeVar("T", bound="OperationApprovalPolicy")


@_attrs_define
class OperationApprovalPolicy:
    """Typed public fields for governed operation policy.

    Unknown fields remain round-trippable so tenant extensions do not break,
    while generated clients discover the policy keys enforced by Lodge.

        Attributes:
            allow_auto_execute (bool | None | Unset):
            allow_parallel_runs (bool | None | Unset):
            allow_self_approval (bool | None | Unset): False stops the user who proposed a run, and for agent output the
                user who launched the agent, from approving it. Default true.
            approver_roles (list[str] | None | Unset): Role ids or role keys allowed to approve, reject, or request revision
                of this operation's runs, in addition to operation.run.approve.
            blocked_target_properties (list[str] | None | Unset):
            required_role (None | OperationApprovalPolicyRequiredRoleType0 | Unset):
            required_target_properties (list[str] | None | Unset):
            requires_approval (bool | None | Unset):
            review_agent_output (bool | None | Unset): agent_task operations only. True holds the values the agent reports
                in pending_output_review until a reviewer approves them; nothing is written before that. Default false.
            review_decisions (list[OperationApprovalPolicyReviewDecisionsType0Item] | None | Unset):
            revision_state (None | str | Unset):
    """

    allow_auto_execute: bool | None | Unset = UNSET
    allow_parallel_runs: bool | None | Unset = UNSET
    allow_self_approval: bool | None | Unset = UNSET
    approver_roles: list[str] | None | Unset = UNSET
    blocked_target_properties: list[str] | None | Unset = UNSET
    required_role: None | OperationApprovalPolicyRequiredRoleType0 | Unset = UNSET
    required_target_properties: list[str] | None | Unset = UNSET
    requires_approval: bool | None | Unset = UNSET
    review_agent_output: bool | None | Unset = UNSET
    review_decisions: list[OperationApprovalPolicyReviewDecisionsType0Item] | None | Unset = UNSET
    revision_state: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        allow_auto_execute: bool | None | Unset
        if isinstance(self.allow_auto_execute, Unset):
            allow_auto_execute = UNSET
        else:
            allow_auto_execute = self.allow_auto_execute

        allow_parallel_runs: bool | None | Unset
        if isinstance(self.allow_parallel_runs, Unset):
            allow_parallel_runs = UNSET
        else:
            allow_parallel_runs = self.allow_parallel_runs

        allow_self_approval: bool | None | Unset
        if isinstance(self.allow_self_approval, Unset):
            allow_self_approval = UNSET
        else:
            allow_self_approval = self.allow_self_approval

        approver_roles: list[str] | None | Unset
        if isinstance(self.approver_roles, Unset):
            approver_roles = UNSET
        elif isinstance(self.approver_roles, list):
            approver_roles = self.approver_roles

        else:
            approver_roles = self.approver_roles

        blocked_target_properties: list[str] | None | Unset
        if isinstance(self.blocked_target_properties, Unset):
            blocked_target_properties = UNSET
        elif isinstance(self.blocked_target_properties, list):
            blocked_target_properties = self.blocked_target_properties

        else:
            blocked_target_properties = self.blocked_target_properties

        required_role: None | str | Unset
        if isinstance(self.required_role, Unset):
            required_role = UNSET
        elif isinstance(self.required_role, OperationApprovalPolicyRequiredRoleType0):
            required_role = self.required_role.value
        else:
            required_role = self.required_role

        required_target_properties: list[str] | None | Unset
        if isinstance(self.required_target_properties, Unset):
            required_target_properties = UNSET
        elif isinstance(self.required_target_properties, list):
            required_target_properties = self.required_target_properties

        else:
            required_target_properties = self.required_target_properties

        requires_approval: bool | None | Unset
        if isinstance(self.requires_approval, Unset):
            requires_approval = UNSET
        else:
            requires_approval = self.requires_approval

        review_agent_output: bool | None | Unset
        if isinstance(self.review_agent_output, Unset):
            review_agent_output = UNSET
        else:
            review_agent_output = self.review_agent_output

        review_decisions: list[str] | None | Unset
        if isinstance(self.review_decisions, Unset):
            review_decisions = UNSET
        elif isinstance(self.review_decisions, list):
            review_decisions = []
            for review_decisions_type_0_item_data in self.review_decisions:
                review_decisions_type_0_item = review_decisions_type_0_item_data.value
                review_decisions.append(review_decisions_type_0_item)

        else:
            review_decisions = self.review_decisions

        revision_state: None | str | Unset
        if isinstance(self.revision_state, Unset):
            revision_state = UNSET
        else:
            revision_state = self.revision_state

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if allow_auto_execute is not UNSET:
            field_dict["allow_auto_execute"] = allow_auto_execute
        if allow_parallel_runs is not UNSET:
            field_dict["allow_parallel_runs"] = allow_parallel_runs
        if allow_self_approval is not UNSET:
            field_dict["allow_self_approval"] = allow_self_approval
        if approver_roles is not UNSET:
            field_dict["approver_roles"] = approver_roles
        if blocked_target_properties is not UNSET:
            field_dict["blocked_target_properties"] = blocked_target_properties
        if required_role is not UNSET:
            field_dict["required_role"] = required_role
        if required_target_properties is not UNSET:
            field_dict["required_target_properties"] = required_target_properties
        if requires_approval is not UNSET:
            field_dict["requires_approval"] = requires_approval
        if review_agent_output is not UNSET:
            field_dict["review_agent_output"] = review_agent_output
        if review_decisions is not UNSET:
            field_dict["review_decisions"] = review_decisions
        if revision_state is not UNSET:
            field_dict["revision_state"] = revision_state

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)

        def _parse_allow_auto_execute(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        allow_auto_execute = _parse_allow_auto_execute(d.pop("allow_auto_execute", UNSET))

        def _parse_allow_parallel_runs(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        allow_parallel_runs = _parse_allow_parallel_runs(d.pop("allow_parallel_runs", UNSET))

        def _parse_allow_self_approval(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        allow_self_approval = _parse_allow_self_approval(d.pop("allow_self_approval", UNSET))

        def _parse_approver_roles(data: object) -> list[str] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                approver_roles_type_0 = cast(list[str], data)

                return approver_roles_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[str] | None | Unset, data)

        approver_roles = _parse_approver_roles(d.pop("approver_roles", UNSET))

        def _parse_blocked_target_properties(data: object) -> list[str] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                blocked_target_properties_type_0 = cast(list[str], data)

                return blocked_target_properties_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[str] | None | Unset, data)

        blocked_target_properties = _parse_blocked_target_properties(d.pop("blocked_target_properties", UNSET))

        def _parse_required_role(data: object) -> None | OperationApprovalPolicyRequiredRoleType0 | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                required_role_type_0 = OperationApprovalPolicyRequiredRoleType0(data)

                return required_role_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | OperationApprovalPolicyRequiredRoleType0 | Unset, data)

        required_role = _parse_required_role(d.pop("required_role", UNSET))

        def _parse_required_target_properties(data: object) -> list[str] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                required_target_properties_type_0 = cast(list[str], data)

                return required_target_properties_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[str] | None | Unset, data)

        required_target_properties = _parse_required_target_properties(d.pop("required_target_properties", UNSET))

        def _parse_requires_approval(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        requires_approval = _parse_requires_approval(d.pop("requires_approval", UNSET))

        def _parse_review_agent_output(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        review_agent_output = _parse_review_agent_output(d.pop("review_agent_output", UNSET))

        def _parse_review_decisions(
            data: object,
        ) -> list[OperationApprovalPolicyReviewDecisionsType0Item] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                review_decisions_type_0 = []
                _review_decisions_type_0 = data
                for review_decisions_type_0_item_data in _review_decisions_type_0:
                    review_decisions_type_0_item = OperationApprovalPolicyReviewDecisionsType0Item(
                        review_decisions_type_0_item_data
                    )

                    review_decisions_type_0.append(review_decisions_type_0_item)

                return review_decisions_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[OperationApprovalPolicyReviewDecisionsType0Item] | None | Unset, data)

        review_decisions = _parse_review_decisions(d.pop("review_decisions", UNSET))

        def _parse_revision_state(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        revision_state = _parse_revision_state(d.pop("revision_state", UNSET))

        operation_approval_policy = cls(
            allow_auto_execute=allow_auto_execute,
            allow_parallel_runs=allow_parallel_runs,
            allow_self_approval=allow_self_approval,
            approver_roles=approver_roles,
            blocked_target_properties=blocked_target_properties,
            required_role=required_role,
            required_target_properties=required_target_properties,
            requires_approval=requires_approval,
            review_agent_output=review_agent_output,
            review_decisions=review_decisions,
            revision_state=revision_state,
        )

        operation_approval_policy.additional_properties = d
        return operation_approval_policy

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
