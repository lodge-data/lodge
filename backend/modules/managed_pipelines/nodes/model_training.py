"""The node that trains a model version from a Data Table and evaluates the candidate."""

from __future__ import annotations

from backend.models.pipelines import ManagedPipelineNodeType
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.nodes.constants import (
    NODE_PROGRESS_EVENT,
    RUN_PARAMETERS_FIELD_SCHEMA,
    UPSTREAM_NODE_FIELD_SCHEMA,
)
from backend.modules.managed_pipelines.nodes.types import (
    PipelineNodeDefinition,
    PipelineNodePort,
)
from backend.modules.managed_pipelines.typed_io import UPSTREAM_KEY
from backend.modules.managed_pipelines.typed_io.common import MODEL_VERSION_ASSET_KIND

#: The role an upstream step gives the table to train on, and the table to evaluate on.
TRAINING_DATASET_ROLE = "training_dataset"
EVALUATION_DATASET_ROLE = "evaluation_dataset"
#: A run's time limit, as the model-runs API bounds it.
MIN_RUNTIME_SECONDS = 60
MAX_RUNTIME_SECONDS = 604_800

MODEL_TRAINING_NODE_DEFINITIONS: tuple[PipelineNodeDefinition, ...] = (
    PipelineNodeDefinition(
        key="model:train",
        node_type=ManagedPipelineNodeType.MODEL_TRAIN.value,
        category="model",
        label="Train model",
        description=(
            "Train a new candidate version of a model on a Data Table, wait for it, "
            "then evaluate the candidate on a separate held-out table. The candidate "
            "waits for a person to approve it in the model's Versions tab. When the "
            "training and held-out data are the same as the last successful run, the "
            "step reuses that run instead of training again."
        ),
        icon="brain",
        color="violet",
        draft_config_schema={
            "type": "object",
            "properties": {
                "model_id": {
                    "type": "string",
                    "format": "uuid",
                    "title": "Model",
                    "description": "The model to train. Each run adds a candidate version.",
                    "x-lodge-picker": "model",
                },
                "source_model_version_id": {
                    "type": "string",
                    "format": "uuid",
                    "title": "Train from version",
                    "description": (
                        "The version whose code trains the new one. Leave empty to "
                        "always train from the newest approved version."
                    ),
                    "x-lodge-picker": "model_version",
                },
                "compute_profile_id": {
                    "type": "string",
                    "format": "uuid",
                    "title": "Compute",
                    "description": "Where training runs. Leave empty for the model's default.",
                    "x-lodge-picker": "compute_profile",
                },
                "training_datatable_id": {
                    "type": "string",
                    "format": "uuid",
                    "title": "Training table",
                    "description": (
                        "Leave empty to use the table the previous step produced "
                        f"(its {TRAINING_DATASET_ROLE} table, or its only table)."
                    ),
                    "x-lodge-picker": "datatable",
                },
                "evaluation_datatable_id": {
                    "type": "string",
                    "format": "uuid",
                    "title": "Held-out table",
                    "description": (
                        "Rows the candidate is evaluated on and never trained on. Leave "
                        f"empty to use the previous step's {EVALUATION_DATASET_ROLE} table. "
                        "Without one the candidate needs an evaluation before approval."
                    ),
                    "x-lodge-picker": "datatable",
                },
                "max_runtime_seconds": {
                    "type": "integer",
                    "title": "Time limit per run (seconds)",
                    "minimum": MIN_RUNTIME_SECONDS,
                    "maximum": MAX_RUNTIME_SECONDS,
                    "description": "Leave empty for the compute profile's limit.",
                },
                "train_when_unchanged": {
                    "type": "boolean",
                    "default": False,
                    "title": "Train even when the data is unchanged",
                    "description": (
                        "Off: a run whose training and held-out rows match the last "
                        "successful run reuses its candidate."
                    ),
                },
                "parameters": {
                    **RUN_PARAMETERS_FIELD_SCHEMA,
                    "description": "Named values handed to the training run.",
                },
                UPSTREAM_KEY: UPSTREAM_NODE_FIELD_SCHEMA,
            },
            "required": ["model_id"],
        },
        executable_required_config=frozenset({"model_id"}),
        step_asset=("model", "model_id"),
        optional_config=frozenset(
            {
                "source_model_version_id",
                "compute_profile_id",
                "training_datatable_id",
                "evaluation_datatable_id",
                "max_runtime_seconds",
                "train_when_unchanged",
                "parameters",
                UPSTREAM_KEY,
            }
        ),
        default_config={"train_when_unchanged": False},
        input_ports=(
            PipelineNodePort(
                key="tables",
                label="Training and held-out tables",
                asset_kind=AssetKind.DATATABLE.value,
                direction="input",
                cardinality="many",
                required=False,
            ),
        ),
        output_ports=(
            PipelineNodePort(
                key="version",
                label="Candidate version",
                asset_kind=MODEL_VERSION_ASSET_KIND,
                direction="output",
                cardinality="one",
            ),
        ),
        emitted_events=("model.training_finished",),
        progress_events=(NODE_PROGRESS_EVENT,),
        runtime_handler="model_train",
    ),
)

__all__ = [
    "EVALUATION_DATASET_ROLE",
    "MAX_RUNTIME_SECONDS",
    "MIN_RUNTIME_SECONDS",
    "MODEL_TRAINING_NODE_DEFINITIONS",
    "TRAINING_DATASET_ROLE",
]
