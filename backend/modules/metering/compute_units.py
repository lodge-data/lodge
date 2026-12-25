"""Compute is metered and billed in vCPU-milliseconds (``compute_ms``).

A worker attempt settles its wall time multiplied by the vCPUs of its execution
slot (``settings.worker_vcpus``: the replica's vCPUs over its actor threads),
so a 4-vCPU materialization job hour counts four times a 1-vCPU worker hour,
as it costs four times as much.

Lodge-hosted model inference (M2 encoder, M3 reranker, any governed model
deployment) runs on serving replicas that may carry more memory per vCPU and a
GPU. Each request settles its share of its replica in vCPU-equivalents:

* one unit is a vCPU with its 2 GiB of memory for the time it ran;
* memory above 2 GiB per vCPU counts ``EXTRA_GIB_VCPU_EQUIVALENT`` a GiB;
* a GPU counts its entry in ``GPU_VCPU_EQUIVALENTS``;
* an accelerator without an entry converts its serving profile's configured
  GPU rate at ``settings.compute_unit_rate_microusd`` a unit-hour.

Every tenant is billed the same compute price per unit, whatever hardware
served it.
"""

from __future__ import annotations

import math
from typing import Protocol

from backend.config import settings

#: vCPU-hour units one GPU-hour of each accelerator counts as.
GPU_VCPU_EQUIVALENTS: dict[str, float] = {"NVIDIA T4": 2.433}
#: GiB of memory each vCPU unit already includes.
BASELINE_GIB_PER_VCPU = 2.0
#: vCPU-hour units one GiB-hour of memory above the baseline counts as.
EXTRA_GIB_VCPU_EQUIVALENT = 0.1


class ServingProfile(Protocol):
    cpu_millicores: int
    memory_mib: int
    accelerator_name: str | None
    accelerator_count: int
    concurrent_requests: int
    gpu_rate_microusd_per_second: int


def _unit_rate_usd() -> float:
    return settings.compute_unit_rate_microusd / 1_000_000


def azure_cost_compute_ms(cost_microusd: int) -> int:
    """vCPU-milliseconds a provider charge of ``cost_microusd`` converts to.

    An Azure ML model run is billed by Azure at its instance's rate card, not
    by vCPU, so its charge is converted to vCPU-hour units at
    ``settings.compute_unit_rate_microusd`` and metered like a worker or a
    serving replica.
    """
    units = max(0, cost_microusd) / 1_000_000 / _unit_rate_usd()
    return math.ceil(units * 3_600_000)


def worker_compute_ms(wall_ms: int) -> int:
    """vCPU-milliseconds a worker attempt of ``wall_ms`` consumed on this replica."""
    return max(0, math.ceil(wall_ms * settings.worker_vcpus))


def replica_vcpu_equivalents(profile: ServingProfile) -> float:
    """vCPU-hour units one hour of this serving replica counts as."""
    vcpus = profile.cpu_millicores / 1000
    extra_gib = max(0.0, profile.memory_mib / 1024 - vcpus * BASELINE_GIB_PER_VCPU)
    units = vcpus + extra_gib * EXTRA_GIB_VCPU_EQUIVALENT
    if profile.accelerator_count:
        measured = GPU_VCPU_EQUIVALENTS.get(profile.accelerator_name or "")
        if measured is None:
            # No fixed ratio: convert the profile's configured GPU rate.
            hourly_usd = profile.gpu_rate_microusd_per_second * 3600 / 1_000_000
            measured = hourly_usd / _unit_rate_usd()
        units += profile.accelerator_count * measured
    return units


def inference_compute_ms(profile: ServingProfile, latency_ms: int) -> int:
    """vCPU-milliseconds one request of ``latency_ms`` uses of its replica.

    A replica serves ``concurrent_requests`` at once, so each request is
    charged that share of the replica for the time it ran.
    """
    share = replica_vcpu_equivalents(profile) / max(1, profile.concurrent_requests)
    return max(0, math.ceil(latency_ms * share))
