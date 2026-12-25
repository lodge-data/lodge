"""Hugging Face-compatible README rendering for governed model-card revisions."""

from __future__ import annotations

from typing import Any

import yaml


def _model(evidence: dict[str, Any]) -> dict[str, Any]:
    value = evidence.get("model")
    return value if isinstance(value, dict) else {}


def _policy(model: dict[str, Any], key: str) -> dict[str, Any]:
    release_policy = model.get("release_policy")
    if not isinstance(release_policy, dict):
        return {}
    value = release_policy.get(key)
    return value if isinstance(value, dict) else {}


def _role(model: dict[str, Any]) -> str | None:
    if _policy(model, "resolution_scorer").get("enabled") is True:
        return "resolution-scorer"
    if _policy(model, "entity_encoder").get("enabled") is True:
        return "entity-encoder"
    return None


def _pipeline_tag(model: dict[str, Any], role: str | None) -> str | None:
    if role == "resolution-scorer":
        return "text-classification"
    if role == "entity-encoder":
        return "feature-extraction"
    if model.get("task_type") == "regression":
        return "tabular-regression"
    if model.get("task_type") == "classification":
        return "tabular-classification"
    return None


def _library_name(model: dict[str, Any], role: str | None) -> str:
    if role == "entity-encoder":
        return "sentence-transformers"
    if role == "resolution-scorer":
        return "transformers"
    return "lodge"


def _base_model(model: dict[str, Any]) -> str | None:
    training_spec = model.get("training_spec")
    if not isinstance(training_spec, dict):
        return None
    manifest = training_spec.get("manifest")
    if not isinstance(manifest, dict):
        return None
    value = manifest.get("base_model")
    return value.strip() if isinstance(value, str) and value.strip() else None


def _latest_metrics(evidence: dict[str, Any]) -> dict[str, float | int]:
    versions = evidence.get("versions")
    if not isinstance(versions, list) or not versions:
        return {}
    latest = versions[-1]
    metrics = latest.get("metrics") if isinstance(latest, dict) else None
    if not isinstance(metrics, dict):
        return {}
    return {
        str(name): value
        for name, value in metrics.items()
        if isinstance(value, (int, float)) and not isinstance(value, bool)
    }


def _documentation_section(documentation: str | None) -> str:
    """The version's own technical documentation, with its headings nested under one section."""
    if not documentation:
        return ""
    lines: list[str] = []
    fence: str | None = None
    for line in documentation.strip().splitlines():
        stripped = line.lstrip()
        marker = stripped[:3]
        if marker in ("```", "~~~"):
            fence = None if fence == marker else (fence or marker)
            lines.append(line)
        elif fence is None and stripped.startswith("#"):
            lines.append("##" + stripped)  # nest the author's headings under this section
        else:
            lines.append(line)
    if fence is not None:
        lines.append(fence)  # an unclosed code fence must not swallow the sections after it
    return "## Technical Documentation\n\n" + "\n".join(lines) + "\n\n"


def _bullets(values: list[str], *, empty: str) -> str:
    return "\n".join(f"- {value}" for value in values) if values else f"- {empty}"


def _metrics_table(metrics: dict[str, float | int]) -> str:
    if not metrics:
        return "No frozen evaluation metrics are recorded for this card scope."
    rows = ["| Metric | Value |", "| --- | ---: |"]
    rows.extend(
        f"| {name.replace('_', ' ').title()} | {value:g} |" for name, value in metrics.items()
    )
    return "\n".join(rows)


def render_hugging_face_card(
    *,
    evidence: dict[str, Any],
    summary: str,
    intended_uses: list[str],
    out_of_scope_uses: list[str],
    limitations: list[str],
    ethical_considerations: list[str],
    owners: list[str],
    tags: list[str],
    review_status: str,
    risk_rating: str,
    revision: int,
    documentation_markdown: str | None = None,
) -> tuple[dict[str, Any], str]:
    """Return parsed metadata and a portable Hugging Face model-card README."""

    model = _model(evidence)
    role = _role(model)
    pipeline_tag = _pipeline_tag(model, role)
    metadata: dict[str, Any] = {
        "library_name": _library_name(model, role),
        "tags": list(dict.fromkeys([*tags, "lodge", "governed-model", *([role] if role else [])])),
    }
    if pipeline_tag:
        metadata["pipeline_tag"] = pipeline_tag
    base_model = _base_model(model)
    if base_model:
        metadata["base_model"] = base_model
    metric_names = list(_latest_metrics(evidence))
    if metric_names:
        metadata["metrics"] = metric_names

    name = str(model.get("name") or "Model")
    model_type = role.replace("-", " ") if role else str(model.get("task_type") or "model")
    training_spec = model.get("training_spec")
    mode = training_spec.get("mode") if isinstance(training_spec, dict) else None
    input_schema = model.get("input_schema")
    columns = input_schema.get("columns") if isinstance(input_schema, dict) else None
    input_count = len(columns) if isinstance(columns, list) else None
    captured_at = str(evidence.get("captured_at") or "Not recorded")
    metrics = _latest_metrics(evidence)
    frontmatter = yaml.safe_dump(metadata, sort_keys=False, allow_unicode=True).strip()
    owner_text = ", ".join(owners) if owners else "Not recorded"
    training_detail = (
        f"This revision uses Lodge's governed {str(mode).replace('_', ' ')} training path."
        if mode
        else "Training procedure is not specified."
    )
    input_detail = (
        f"The frozen input contract contains {input_count} feature columns."
        if input_count is not None
        else "The frozen input contract is attached to the governed model version."
    )
    responsible_use_empty = "No additional responsible-use recommendations have been recorded."
    versions = evidence.get("versions", [])
    runs = evidence.get("runs", [])
    deployments = evidence.get("deployments", [])
    version_count = len(versions) if isinstance(versions, list) else 0
    run_count = len(runs) if isinstance(runs, list) else 0
    deployment_count = len(deployments) if isinstance(deployments, list) else 0
    withheld = evidence.get("withheld")
    withheld_count = (
        sum(value for value in withheld.values() if isinstance(value, int))
        if isinstance(withheld, dict)
        else 0
    )
    withheld_line = (
        f"- **Withheld history:** {withheld_count} saved versions or runs whose original "
        "inputs can no longer be verified\n"
        if withheld_count
        else ""
    )
    body = f"""# {name}

## Model Details

### Model Description

{summary}

- **Developed by:** {owner_text}
- **Model type:** {model_type}
- **Task:** {pipeline_tag or str(model.get("task_type") or "Not recorded").replace("_", " ")}
- **Base model:** {base_model or "Not applicable or not recorded"}
- **Lodge model asset:** `{model.get("id", "Not recorded")}`

{_documentation_section(documentation_markdown)}## Uses

### Direct Use

{_bullets(intended_uses, empty="No approved direct uses have been recorded.")}

### Out-of-Scope Use

{_bullets(out_of_scope_uses, empty="No out-of-scope uses have been recorded.")}

## Bias, Risks, and Limitations

{_bullets(limitations, empty="No limitations have been recorded.")}

### Recommendations

{_bullets(ethical_considerations, empty=responsible_use_empty)}

## Training Details

### Training Data

{input_detail} This input contract does not establish the provenance of the data used to train the
weights. Consult the recorded evidence and limitations for training-data provenance. The exact
schema, version hashes, and lineage remain in Lodge's captured evidence.

### Training Procedure

{training_detail}

## Evaluation

### Results

{_metrics_table(metrics)}

## Model Card Contact

{_bullets(owners, empty="No model-card contact has been recorded.")}

## Governance and Evidence

- **Review status:** {review_status.replace("_", " ")}
- **Risk rating:** {risk_rating}
- **Card revision:** {revision}
- **Evidence captured:** {captured_at}
- **Model versions captured:** {version_count}
- **Runs captured:** {run_count}
- **Deployments captured:** {deployment_count}
{withheld_line}"""
    return metadata, f"---\n{frontmatter}\n---\n\n{body.strip()}\n"


__all__ = ["render_hugging_face_card"]
