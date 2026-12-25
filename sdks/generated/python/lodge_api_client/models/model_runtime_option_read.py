from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.model_runtime_option_read_availability import ModelRuntimeOptionReadAvailability
from ..models.model_runtime_option_read_default_scope_type_0 import ModelRuntimeOptionReadDefaultScopeType0
from ..models.model_runtime_option_read_pricing_unit import ModelRuntimeOptionReadPricingUnit
from ..models.model_runtime_option_read_workload import ModelRuntimeOptionReadWorkload

T = TypeVar("T", bound="ModelRuntimeOptionRead")


@_attrs_define
class ModelRuntimeOptionRead:
    """
    Attributes:
        accelerator_count (int):
        accelerator_memory_mib (int):
        accelerator_name (None | str):
        availability (ModelRuntimeOptionReadAvailability):
        availability_detail (str):
        compatibility_detail (str):
        compatible (bool):
        cpu_cores (float):
        default_scope (ModelRuntimeOptionReadDefaultScopeType0 | None):
        display_name (str):
        estimated_hourly_rate_microusd (int | None):
        hardware_name (str):
        id (UUID):
        memory_mib (int | None):
        pricing_unit (ModelRuntimeOptionReadPricingUnit):
        provider (str):
        rate_source (None | str):
        rate_updated_at (datetime.datetime | None):
        region (str):
        workload (ModelRuntimeOptionReadWorkload):
    """

    accelerator_count: int
    accelerator_memory_mib: int
    accelerator_name: None | str
    availability: ModelRuntimeOptionReadAvailability
    availability_detail: str
    compatibility_detail: str
    compatible: bool
    cpu_cores: float
    default_scope: ModelRuntimeOptionReadDefaultScopeType0 | None
    display_name: str
    estimated_hourly_rate_microusd: int | None
    hardware_name: str
    id: UUID
    memory_mib: int | None
    pricing_unit: ModelRuntimeOptionReadPricingUnit
    provider: str
    rate_source: None | str
    rate_updated_at: datetime.datetime | None
    region: str
    workload: ModelRuntimeOptionReadWorkload
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        accelerator_count = self.accelerator_count

        accelerator_memory_mib = self.accelerator_memory_mib

        accelerator_name: None | str
        accelerator_name = self.accelerator_name

        availability = self.availability.value

        availability_detail = self.availability_detail

        compatibility_detail = self.compatibility_detail

        compatible = self.compatible

        cpu_cores = self.cpu_cores

        default_scope: None | str
        if isinstance(self.default_scope, ModelRuntimeOptionReadDefaultScopeType0):
            default_scope = self.default_scope.value
        else:
            default_scope = self.default_scope

        display_name = self.display_name

        estimated_hourly_rate_microusd: int | None
        estimated_hourly_rate_microusd = self.estimated_hourly_rate_microusd

        hardware_name = self.hardware_name

        id = str(self.id)

        memory_mib: int | None
        memory_mib = self.memory_mib

        pricing_unit = self.pricing_unit.value

        provider = self.provider

        rate_source: None | str
        rate_source = self.rate_source

        rate_updated_at: None | str
        if isinstance(self.rate_updated_at, datetime.datetime):
            rate_updated_at = self.rate_updated_at.isoformat()
        else:
            rate_updated_at = self.rate_updated_at

        region = self.region

        workload = self.workload.value

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "accelerator_count": accelerator_count,
                "accelerator_memory_mib": accelerator_memory_mib,
                "accelerator_name": accelerator_name,
                "availability": availability,
                "availability_detail": availability_detail,
                "compatibility_detail": compatibility_detail,
                "compatible": compatible,
                "cpu_cores": cpu_cores,
                "default_scope": default_scope,
                "display_name": display_name,
                "estimated_hourly_rate_microusd": estimated_hourly_rate_microusd,
                "hardware_name": hardware_name,
                "id": id,
                "memory_mib": memory_mib,
                "pricing_unit": pricing_unit,
                "provider": provider,
                "rate_source": rate_source,
                "rate_updated_at": rate_updated_at,
                "region": region,
                "workload": workload,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        accelerator_count = d.pop("accelerator_count")

        accelerator_memory_mib = d.pop("accelerator_memory_mib")

        def _parse_accelerator_name(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        accelerator_name = _parse_accelerator_name(d.pop("accelerator_name"))

        availability = ModelRuntimeOptionReadAvailability(d.pop("availability"))

        availability_detail = d.pop("availability_detail")

        compatibility_detail = d.pop("compatibility_detail")

        compatible = d.pop("compatible")

        cpu_cores = d.pop("cpu_cores")

        def _parse_default_scope(data: object) -> ModelRuntimeOptionReadDefaultScopeType0 | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                default_scope_type_0 = ModelRuntimeOptionReadDefaultScopeType0(data)

                return default_scope_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(ModelRuntimeOptionReadDefaultScopeType0 | None, data)

        default_scope = _parse_default_scope(d.pop("default_scope"))

        display_name = d.pop("display_name")

        def _parse_estimated_hourly_rate_microusd(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        estimated_hourly_rate_microusd = _parse_estimated_hourly_rate_microusd(d.pop("estimated_hourly_rate_microusd"))

        hardware_name = d.pop("hardware_name")

        id = UUID(d.pop("id"))

        def _parse_memory_mib(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        memory_mib = _parse_memory_mib(d.pop("memory_mib"))

        pricing_unit = ModelRuntimeOptionReadPricingUnit(d.pop("pricing_unit"))

        provider = d.pop("provider")

        def _parse_rate_source(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        rate_source = _parse_rate_source(d.pop("rate_source"))

        def _parse_rate_updated_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                rate_updated_at_type_0 = datetime.datetime.fromisoformat(data)

                return rate_updated_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        rate_updated_at = _parse_rate_updated_at(d.pop("rate_updated_at"))

        region = d.pop("region")

        workload = ModelRuntimeOptionReadWorkload(d.pop("workload"))

        model_runtime_option_read = cls(
            accelerator_count=accelerator_count,
            accelerator_memory_mib=accelerator_memory_mib,
            accelerator_name=accelerator_name,
            availability=availability,
            availability_detail=availability_detail,
            compatibility_detail=compatibility_detail,
            compatible=compatible,
            cpu_cores=cpu_cores,
            default_scope=default_scope,
            display_name=display_name,
            estimated_hourly_rate_microusd=estimated_hourly_rate_microusd,
            hardware_name=hardware_name,
            id=id,
            memory_mib=memory_mib,
            pricing_unit=pricing_unit,
            provider=provider,
            rate_source=rate_source,
            rate_updated_at=rate_updated_at,
            region=region,
            workload=workload,
        )

        model_runtime_option_read.additional_properties = d
        return model_runtime_option_read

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
