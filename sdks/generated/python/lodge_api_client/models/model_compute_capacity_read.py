from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.model_compute_capacity_read_policy_scope import ModelComputeCapacityReadPolicyScope

if TYPE_CHECKING:
    from ..models.model_compute_option_read import ModelComputeOptionRead


T = TypeVar("T", bound="ModelComputeCapacityRead")


@_attrs_define
class ModelComputeCapacityRead:
    """Current Lodge-side budget and concurrency headroom for a project.

    Attributes:
        active_gpu_runs (int):
        active_runs (int):
        max_concurrent_gpu_runs (int):
        max_concurrent_runs (int):
        month_start (datetime.datetime):
        monthly_budget_microusd (int):
        monthly_committed_microusd (int):
        monthly_remaining_microusd (int):
        per_run_limit_microusd (int):
        policy_id (UUID):
        policy_scope (ModelComputeCapacityReadPolicyScope):
        profiles (list[ModelComputeOptionRead]):
    """

    active_gpu_runs: int
    active_runs: int
    max_concurrent_gpu_runs: int
    max_concurrent_runs: int
    month_start: datetime.datetime
    monthly_budget_microusd: int
    monthly_committed_microusd: int
    monthly_remaining_microusd: int
    per_run_limit_microusd: int
    policy_id: UUID
    policy_scope: ModelComputeCapacityReadPolicyScope
    profiles: list[ModelComputeOptionRead]
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        active_gpu_runs = self.active_gpu_runs

        active_runs = self.active_runs

        max_concurrent_gpu_runs = self.max_concurrent_gpu_runs

        max_concurrent_runs = self.max_concurrent_runs

        month_start = self.month_start.isoformat()

        monthly_budget_microusd = self.monthly_budget_microusd

        monthly_committed_microusd = self.monthly_committed_microusd

        monthly_remaining_microusd = self.monthly_remaining_microusd

        per_run_limit_microusd = self.per_run_limit_microusd

        policy_id = str(self.policy_id)

        policy_scope = self.policy_scope.value

        profiles = []
        for profiles_item_data in self.profiles:
            profiles_item = profiles_item_data.to_dict()
            profiles.append(profiles_item)

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "active_gpu_runs": active_gpu_runs,
                "active_runs": active_runs,
                "max_concurrent_gpu_runs": max_concurrent_gpu_runs,
                "max_concurrent_runs": max_concurrent_runs,
                "month_start": month_start,
                "monthly_budget_microusd": monthly_budget_microusd,
                "monthly_committed_microusd": monthly_committed_microusd,
                "monthly_remaining_microusd": monthly_remaining_microusd,
                "per_run_limit_microusd": per_run_limit_microusd,
                "policy_id": policy_id,
                "policy_scope": policy_scope,
                "profiles": profiles,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.model_compute_option_read import ModelComputeOptionRead  # noqa: PLC0415

        d = dict(src_dict)
        active_gpu_runs = d.pop("active_gpu_runs")

        active_runs = d.pop("active_runs")

        max_concurrent_gpu_runs = d.pop("max_concurrent_gpu_runs")

        max_concurrent_runs = d.pop("max_concurrent_runs")

        month_start = datetime.datetime.fromisoformat(d.pop("month_start"))

        monthly_budget_microusd = d.pop("monthly_budget_microusd")

        monthly_committed_microusd = d.pop("monthly_committed_microusd")

        monthly_remaining_microusd = d.pop("monthly_remaining_microusd")

        per_run_limit_microusd = d.pop("per_run_limit_microusd")

        policy_id = UUID(d.pop("policy_id"))

        policy_scope = ModelComputeCapacityReadPolicyScope(d.pop("policy_scope"))

        profiles = []
        _profiles = d.pop("profiles")
        for profiles_item_data in _profiles:
            profiles_item = ModelComputeOptionRead.from_dict(profiles_item_data)

            profiles.append(profiles_item)

        model_compute_capacity_read = cls(
            active_gpu_runs=active_gpu_runs,
            active_runs=active_runs,
            max_concurrent_gpu_runs=max_concurrent_gpu_runs,
            max_concurrent_runs=max_concurrent_runs,
            month_start=month_start,
            monthly_budget_microusd=monthly_budget_microusd,
            monthly_committed_microusd=monthly_committed_microusd,
            monthly_remaining_microusd=monthly_remaining_microusd,
            per_run_limit_microusd=per_run_limit_microusd,
            policy_id=policy_id,
            policy_scope=policy_scope,
            profiles=profiles,
        )

        model_compute_capacity_read.additional_properties = d
        return model_compute_capacity_read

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
