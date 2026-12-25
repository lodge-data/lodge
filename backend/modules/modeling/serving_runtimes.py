"""Closed registry of Lodge-approved live-serving runtimes."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from backend.modules.modeling.managed_specs import spec_for_version


class ServingRuntimeError(ValueError):
    """A model or profile requested an unsupported serving runtime."""


@dataclass(frozen=True)
class ServingRuntime:
    key: str
    role: str | None
    settings_image_name: str
    uses_gpu_environment: bool

    def image(self, settings: Any) -> str:
        value = str(getattr(settings, self.settings_image_name, "")).strip()
        if not value or "@sha256:" not in value:
            raise ServingRuntimeError(f"{self.key} serving image is not digest-pinned")
        return value

    def environment_resource_id(self, settings: Any) -> str:
        name = (
            "model_serving_azure_gpu_environment_resource_id"
            if self.uses_gpu_environment
            else "model_serving_azure_environment_resource_id"
        )
        value = str(getattr(settings, name, "")).strip()
        if not value:
            raise ServingRuntimeError(f"{self.key} Azure environment is not configured")
        return value


RUNTIMES = {
    "builtin_tabular": ServingRuntime(
        key="builtin_tabular",
        role=None,
        settings_image_name="model_serving_azure_image",
        uses_gpu_environment=False,
    ),
    "lodge_m2_encoder": ServingRuntime(
        key="lodge_m2_encoder",
        role="entity_encoder",
        settings_image_name="model_serving_azure_m2_image",
        uses_gpu_environment=False,
    ),
    "lodge_m1_extractor": ServingRuntime(
        key="lodge_m1_extractor",
        role="entity_extractor",
        settings_image_name="model_serving_azure_m1_image",
        uses_gpu_environment=True,
    ),
    "lodge_m3_resolver": ServingRuntime(
        key="lodge_m3_resolver",
        role="resolution_scorer",
        settings_image_name="model_serving_azure_m3_image",
        uses_gpu_environment=True,
    ),
}


def runtime_for_profile(key: str) -> ServingRuntime:
    try:
        return RUNTIMES[key]
    except KeyError as exc:
        raise ServingRuntimeError(f"Unsupported serving runtime: {key}") from exc


def runtime_for_model(model: Any, version: Any) -> ServingRuntime:
    if version.runtime_kind == "builtin_tabular":
        return RUNTIMES["builtin_tabular"]
    if version.runtime_kind != "approved_custom":
        raise ServingRuntimeError(f"Unsupported model version runtime: {version.runtime_kind}")
    if (
        not isinstance(model.training_spec, dict)
        or model.training_spec.get("kind") != "lodge_managed_import"
    ):
        raise ServingRuntimeError("Approved custom model is not a Lodge-managed platform artifact")
    try:
        spec = spec_for_version(version)
    except ValueError as exc:
        raise ServingRuntimeError(str(exc)) from exc
    policy = (model.release_policy or {}).get(spec.role)
    if (
        not isinstance(policy, dict)
        or policy.get("enabled") is not True
        or policy.get("served_model_id") != spec.served_model_id
        or model.task_type != "classification"
        or model.input_schema != version.input_schema
        or model.output_schema != version.output_schema
    ):
        raise ServingRuntimeError(
            "Current model role and schemas differ from the reviewed managed version"
        )
    mapping = {
        "entity_extractor": "lodge_m1_extractor",
        "resolution_scorer": "lodge_m3_resolver",
        "entity_encoder": "lodge_m2_encoder",
    }
    return RUNTIMES[mapping[spec.role]]


__all__ = ["ServingRuntime", "ServingRuntimeError", "runtime_for_model", "runtime_for_profile"]
