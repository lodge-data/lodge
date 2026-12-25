"""The "Predict" pipeline step's operator-facing settings.

Every setting names a guided control through ``x-lodge-picker`` so the step
inspector never shows a raw id or JSON object. ``x-lodge-trigger-bindable``
marks settings an operator may bind to a field of the trigger payload
(``{"$trigger": "<field>"}``) instead of fixing a value, and
``x-lodge-empty-label`` says what leaving a setting empty means.
"""

from __future__ import annotations

from typing import Any

from backend.models.pipelines import ManagedPipelineNodeType
from backend.modules.managed_pipelines.nodes.constants import (
    NODE_PROGRESS_EVENT,
    RUN_PARAMETERS_FIELD_SCHEMA,
    UUID_FIELD_SCHEMA,
)
from backend.modules.managed_pipelines.nodes.types import PipelineNodeDefinition

MODEL_PREDICT_DRAFT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "model_version_id": {
            **UUID_FIELD_SCHEMA,
            "title": "Model version",
            "x-lodge-picker": "approved_model_version",
            "description": "The approved model version this step runs.",
        },
        "prediction_video_id": {
            **UUID_FIELD_SCHEMA,
            "title": "Video to score",
            "x-lodge-picker": "video",
            "x-lodge-trigger-bindable": True,
            "description": "Score this video. Leave empty to score a table instead.",
        },
        "input_datatable_id": {
            **UUID_FIELD_SCHEMA,
            "title": "Table to score",
            "x-lodge-picker": "datatable",
            "description": "Used when no video is chosen and no step feeds this one.",
        },
        "context_upstream_node_key": {
            "type": "string",
            "title": "Context from step",
            "x-lodge-picker": "upstream_node",
            "description": "An earlier step whose table the model reads as context.",
        },
        "context_datatable_id": {
            **UUID_FIELD_SCHEMA,
            "title": "Context table",
            "x-lodge-picker": "datatable",
            "x-lodge-empty-label": "No context table",
            "description": "A fixed context table, used when no context step is chosen.",
        },
        "parameters": {
            **RUN_PARAMETERS_FIELD_SCHEMA,
            "description": "Named values handed to the model on every run.",
        },
        "output_mapping_template_id": {
            **UUID_FIELD_SCHEMA,
            "title": "Map predictions with",
            "x-lodge-picker": "mapping_template",
            "description": (
                "An ontology mapping applied to each new prediction table so its "
                "rows become entities."
            ),
        },
        "compute_profile_id": {
            **UUID_FIELD_SCHEMA,
            "title": "Compute",
            "x-lodge-picker": "version_compute_profile",
            "description": "Where the model runs. Leave on the default to use the model's.",
        },
        "requested_instances": {
            "type": "integer",
            "minimum": 1,
            "title": "Instances",
            "description": "Machines to run at once. Defaults to 1.",
        },
        "max_runtime_seconds": {
            "type": "integer",
            "minimum": 60,
            "title": "Time limit (seconds)",
            "description": "Stop the run after this long. Defaults to the compute's limit.",
        },
    },
    "required": ["model_version_id"],
}

MODEL_PREDICT_NODE = PipelineNodeDefinition(
    key="model_predict",
    node_type=ManagedPipelineNodeType.MODEL_PREDICT.value,
    category="model",
    label="Predict",
    description=(
        "Score a Data Table, or a project video with an optional context table, "
        "with an approved model version."
    ),
    icon="brain",
    color="violet",
    draft_config_schema=MODEL_PREDICT_DRAFT_SCHEMA,
    executable_required_config=frozenset({"model_version_id"}),
    optional_config=frozenset(
        {
            "input_datatable_id",
            "upstream_node_key",
            "prediction_video_id",
            "context_datatable_id",
            "context_upstream_node_key",
            "output_mapping_template_id",
            "identity_guard",
            "parameters",
            "compute_profile_id",
            "requested_instances",
            "max_runtime_seconds",
        }
    ),
    progress_events=(NODE_PROGRESS_EVENT,),
    runtime_handler="model_predict",
)

__all__ = ["MODEL_PREDICT_DRAFT_SCHEMA", "MODEL_PREDICT_NODE"]
