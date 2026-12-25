from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="ModelComputeOptionRead")


@_attrs_define
class ModelComputeOptionRead:
    """Customer-safe execution shape admitted by the effective policy.

    Attributes:
        code_id (str):
        cores_per_instance (int):
        display_name (str):
        environment_id (str):
        gpu_count_per_instance (int):
        hourly_rate_microusd (int):
        id (UUID):
        instance_type (str):
        max_instances (int):
        max_runtime_seconds (int):
        provider (str):
        quota_name (str):
        region (str):
        runner_kind (str):
        tier (str):
        capacity_check (Literal['at_submission'] | Unset):  Default: 'at_submission'.
        runner_label (None | str | Unset):
        runners_online (int | None | Unset):
    """

    code_id: str
    cores_per_instance: int
    display_name: str
    environment_id: str
    gpu_count_per_instance: int
    hourly_rate_microusd: int
    id: UUID
    instance_type: str
    max_instances: int
    max_runtime_seconds: int
    provider: str
    quota_name: str
    region: str
    runner_kind: str
    tier: str
    capacity_check: Literal["at_submission"] | Unset = "at_submission"
    runner_label: None | str | Unset = UNSET
    runners_online: int | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        code_id = self.code_id

        cores_per_instance = self.cores_per_instance

        display_name = self.display_name

        environment_id = self.environment_id

        gpu_count_per_instance = self.gpu_count_per_instance

        hourly_rate_microusd = self.hourly_rate_microusd

        id = str(self.id)

        instance_type = self.instance_type

        max_instances = self.max_instances

        max_runtime_seconds = self.max_runtime_seconds

        provider = self.provider

        quota_name = self.quota_name

        region = self.region

        runner_kind = self.runner_kind

        tier = self.tier

        capacity_check = self.capacity_check

        runner_label: None | str | Unset
        if isinstance(self.runner_label, Unset):
            runner_label = UNSET
        else:
            runner_label = self.runner_label

        runners_online: int | None | Unset
        if isinstance(self.runners_online, Unset):
            runners_online = UNSET
        else:
            runners_online = self.runners_online

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "code_id": code_id,
                "cores_per_instance": cores_per_instance,
                "display_name": display_name,
                "environment_id": environment_id,
                "gpu_count_per_instance": gpu_count_per_instance,
                "hourly_rate_microusd": hourly_rate_microusd,
                "id": id,
                "instance_type": instance_type,
                "max_instances": max_instances,
                "max_runtime_seconds": max_runtime_seconds,
                "provider": provider,
                "quota_name": quota_name,
                "region": region,
                "runner_kind": runner_kind,
                "tier": tier,
            }
        )
        if capacity_check is not UNSET:
            field_dict["capacity_check"] = capacity_check
        if runner_label is not UNSET:
            field_dict["runner_label"] = runner_label
        if runners_online is not UNSET:
            field_dict["runners_online"] = runners_online

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        code_id = d.pop("code_id")

        cores_per_instance = d.pop("cores_per_instance")

        display_name = d.pop("display_name")

        environment_id = d.pop("environment_id")

        gpu_count_per_instance = d.pop("gpu_count_per_instance")

        hourly_rate_microusd = d.pop("hourly_rate_microusd")

        id = UUID(d.pop("id"))

        instance_type = d.pop("instance_type")

        max_instances = d.pop("max_instances")

        max_runtime_seconds = d.pop("max_runtime_seconds")

        provider = d.pop("provider")

        quota_name = d.pop("quota_name")

        region = d.pop("region")

        runner_kind = d.pop("runner_kind")

        tier = d.pop("tier")

        capacity_check = cast(Literal["at_submission"] | Unset, d.pop("capacity_check", UNSET))
        if capacity_check != "at_submission" and not isinstance(capacity_check, Unset):
            raise ValueError(f"capacity_check must match const 'at_submission', got '{capacity_check}'")

        def _parse_runner_label(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        runner_label = _parse_runner_label(d.pop("runner_label", UNSET))

        def _parse_runners_online(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        runners_online = _parse_runners_online(d.pop("runners_online", UNSET))

        model_compute_option_read = cls(
            code_id=code_id,
            cores_per_instance=cores_per_instance,
            display_name=display_name,
            environment_id=environment_id,
            gpu_count_per_instance=gpu_count_per_instance,
            hourly_rate_microusd=hourly_rate_microusd,
            id=id,
            instance_type=instance_type,
            max_instances=max_instances,
            max_runtime_seconds=max_runtime_seconds,
            provider=provider,
            quota_name=quota_name,
            region=region,
            runner_kind=runner_kind,
            tier=tier,
            capacity_check=capacity_check,
            runner_label=runner_label,
            runners_online=runners_online,
        )

        model_compute_option_read.additional_properties = d
        return model_compute_option_read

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
