"""Technical documentation for a version Lodge's own tabular runner trained."""

from __future__ import annotations

from backend.models.modeling.lifecycle import ModelAsset, ModelRun, ModelVersion


def trained_version_documentation(model: ModelAsset, version: ModelVersion, run: ModelRun) -> str:
    """Technical documentation for a version Lodge trained itself, from its run and result."""
    columns = (version.input_schema or {}).get("columns") or []
    names = [str(c.get("name")) if isinstance(c, dict) else str(c) for c in columns]
    metrics = {
        k: v
        for k, v in (version.metrics_summary or {}).items()
        if isinstance(v, (int, float)) and not isinstance(v, bool)
    }
    training = version.training_summary or {}
    sources = ", ".join(
        str(b.get("display_name") or b.get("datatable_id")) for b in run.input_bindings or []
    )
    lines = [
        f"# {model.name} version {version.version}",
        "",
        f"A {model.task_type} model predicting `{model.target_column}`, trained by Lodge's "
        f"`{version.runtime_kind}` runner in run `{run.id}`.",
        "",
        "## How to use it",
        "",
        "Start a batch prediction run on this version with a table that has the input columns "
        "below; predictions are written to a new table.",
        "",
        "## Inputs",
        "",
        *([f"- `{n}`" for n in names] or ["- The input contract is attached to the version."]),
        "",
        "## Training",
        "",
        f"- Training data: {sources or 'recorded on the training run'}",
        *[
            f"- {k.replace('_', ' ')}: {v}"
            for k, v in training.items()
            if isinstance(v, (str, int, float))
        ],
        "",
        "## Evaluation",
        "",
        *(
            [f"- {k.replace('_', ' ')}: {v:g}" for k, v in metrics.items()]
            or ["- No metrics recorded."]
        ),
        "",
        "Training metrics come from the training run; approval needs an independent evaluation.",
    ]
    return "\n".join(lines) + "\n"


__all__ = ["trained_version_documentation"]
