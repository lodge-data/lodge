"""The run parameters a ``model_predict`` step hands to the model.

A model reads its run parameters from the manifest its runner receives. A
pipeline that scores one uploaded game at a time needs to tell the model
which game, so the step's ``parameters`` object (whose values may be
``$trigger`` bindings) is passed through to the run. The run contract bounds
the final values; this checks the step's own shape when it is saved.
"""

from __future__ import annotations

from typing import Any

from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.modeling.contracts import check_run_parameters

#: Set by the pipeline itself; a step's parameters may not override it.
RUN_NODE_PARAMETER = "managed_pipeline_run_node_id"


def step_parameters(raw: object) -> dict[str, Any]:
    """The step's parameters as a validated object, or a validation error."""

    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ManagedPipelineValidationError("model_predict parameters must be an object")
    if RUN_NODE_PARAMETER in raw:
        raise ManagedPipelineValidationError(
            f"model_predict parameters may not set {RUN_NODE_PARAMETER}; the pipeline sets it"
        )
    try:
        return check_run_parameters(raw)
    except ValueError as exc:
        raise ManagedPipelineValidationError(f"model_predict {exc}") from exc
