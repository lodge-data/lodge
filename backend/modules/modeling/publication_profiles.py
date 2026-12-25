"""The exact certified resource and accounting shape, shared by discovery and binding."""

from backend.models.modeling.serving import ModelServingProfile

PROFILE_FIELDS = (
    "provider",
    "region",
    "runtime_kind",
    "workload_profile_name",
    "accelerator_name",
    "accelerator_count",
    "accelerator_memory_mib",
    "cpu_millicores",
    "memory_mib",
    "cpu_rate_microusd_per_second",
    "memory_gib_rate_microusd_per_second",
    "gpu_rate_microusd_per_second",
    "request_timeout_seconds",
    "max_request_rows",
    "max_request_bytes",
    "concurrent_requests",
    "max_replicas",
)


def resource_profile(profile: ModelServingProfile) -> dict:
    return {name: getattr(profile, name) for name in PROFILE_FIELDS}
