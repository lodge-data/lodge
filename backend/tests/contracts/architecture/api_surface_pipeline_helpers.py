"""Managed-pipeline proof helpers for the API surface contract."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any


def pipeline_boundary_helper_specs(factory: Callable[..., Any]) -> tuple[Any, ...]:
    return (
        factory(
            requirement="project_access",
            name="_mutate_effect",
            module="backend/api/managed_pipelines/writebacks.py",
            required_calls=frozenset({"_load_definition_project", "verify_project_capability"}),
            rationale="Writeback mutation resolves the definition project and approval capability.",
        ),
        factory(
            requirement="project_policy",
            name="_mutate_effect",
            module="backend/api/managed_pipelines/writebacks.py",
            required_calls=frozenset({"_require_effect_content"}),
            rationale="Mutations check saved read admission before changing or returning effects.",
        ),
        factory(
            requirement="project_policy",
            name="_require_effect_content",
            module="backend/api/managed_pipelines/writebacks.py",
            required_calls=frozenset({"require_output_snapshot"}),
            rationale=(
                "Writeback responses verify the current viewer's retained and live read admission."
            ),
        ),
        factory(
            requirement="project_policy",
            name="require_output_snapshot",
            module="backend/modules/managed_pipelines/runtime/snapshot_access.py",
            required_calls=frozenset({"snapshot_reference", "require_snapshot_reference"}),
            rationale=(
                "Saved pipeline values require exact immutable evidence, retained read/export "
                "floors, current source admission and the viewer's current project capability."
            ),
        ),
        factory(
            requirement="project_access",
            name="_set_triggers_enabled",
            module="backend/api/managed_pipelines/definition_crud.py",
            required_calls=frozenset({"_load_definition_project"}),
            rationale="Pause and resume load the definition through its project boundary first.",
        ),
        factory(
            requirement="project_access",
            name="_load_run_project",
            module="backend/api/managed_pipelines/helpers.py",
            required_calls=frozenset({"verify_project_access", "_verify_definition_audience"}),
            rationale=(
                "Managed-pipeline run routes resolve the run's project through "
                "verify_project_access, then apply the definition's audience rule."
            ),
        ),
        factory(
            requirement="auth_protocol",
            name="verify_external_signature",
            module="backend/modules/managed_pipelines/external_triggers.py",
            required_calls=frozenset({"compare_digest", "decrypt_string"}),
            rationale=(
                "External automation ingress authenticates the exact timestamp, event id, "
                "and raw request body with a trigger-scoped encrypted HMAC secret."
            ),
        ),
    )
