"""Pure compatibility checks shared by runtime admission and presentation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class RuntimeCompatibility:
    compatible: bool
    code: str
    detail: str
    status_code: int = 409


def compute_runtime_compatibility(model: Any, profile: Any) -> RuntimeCompatibility:
    video_model = getattr(model, "task_type", None) == "video_events"
    self_hosted = getattr(profile, "provider", None) == "self_hosted"
    if video_model and not self_hosted:
        return RuntimeCompatibility(
            False,
            "self_hosted_runner_required",
            "Video event models run only on a self-hosted runner profile",
        )
    if self_hosted and not video_model:
        return RuntimeCompatibility(
            False,
            "self_hosted_runner_unsupported",
            "Self-hosted runner profiles run uploaded video event models only",
        )
    if video_model:
        return RuntimeCompatibility(True, "compatible", "Compatible with this model", 200)
    spec = model.training_spec if isinstance(model.training_spec, dict) else {}
    mode = spec.get("mode", "no_code")
    if mode not in {"no_code", "code"}:
        return RuntimeCompatibility(
            False,
            "training_mode_invalid",
            "Model development mode must be no_code or code",
            422,
        )
    required_runner = "approved_custom" if mode == "code" else "builtin_tabular"
    if profile.runner_kind != required_runner:
        return RuntimeCompatibility(
            False,
            "runner_kind_mismatch",
            f"{mode} models require a {required_runner} compute profile",
        )
    if mode == "code" and (
        spec.get("code_reference") != profile.code_id
        or spec.get("environment_reference") != profile.environment_id
    ):
        return RuntimeCompatibility(
            False,
            "custom_runner_not_approved",
            "Code and environment references must match the selected approved compute profile",
            403,
        )
    return RuntimeCompatibility(True, "compatible", "Compatible with this model", 200)


__all__ = ["RuntimeCompatibility", "compute_runtime_compatibility"]
