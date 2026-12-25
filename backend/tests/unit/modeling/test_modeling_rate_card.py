"""Unit test keeping the default serving rates consistent with the compute unit rate."""

from __future__ import annotations

from backend.config.modeling import ModelingSettings
from backend.modules.metering.compute_units import (
    BASELINE_GIB_PER_VCPU,
    EXTRA_GIB_VCPU_EQUIVALENT,
    GPU_VCPU_EQUIVALENTS,
)


def test_default_serving_rates_follow_from_the_unit_rate() -> None:
    settings = ModelingSettings()
    unit_second = settings.compute_unit_rate_microusd / 3600
    memory = unit_second * EXTRA_GIB_VCPU_EQUIVALENT

    assert settings.model_serving_m3_rate_microusd_per_gpu_second == round(
        unit_second * GPU_VCPU_EQUIVALENTS["NVIDIA T4"]
    )
    assert settings.model_serving_memory_rate_microusd_per_gib_second == round(memory)
    assert settings.model_serving_cpu_rate_microusd_per_vcpu_second == round(
        unit_second - BASELINE_GIB_PER_VCPU * memory
    )
