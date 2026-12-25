"""Load and validate a bundle's lodge-model.json."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .archive import MODEL_SPEC_NAME
from .claim import INPUT_KINDS

_MAX_SPEC_BYTES = 1024 * 1024


class ModelSpecError(Exception):
    """lodge-model.json is missing or invalid."""


@dataclass(frozen=True)
class ModelSpec:
    entrypoint: tuple[str, ...]
    inputs: dict[str, str]
    #: The entrypoints for evaluation and training; ``entrypoint`` serves batch prediction.
    entrypoints: dict[str, tuple[str, ...]]

    def command_for(self, run_kind: str) -> tuple[str, ...] | None:
        """The command that performs ``run_kind``, or None when the bundle does not offer it."""
        if run_kind == "batch_predict":
            return self.entrypoint
        return self.entrypoints.get(run_kind)


def load_model_spec(bundle_dir: Path) -> ModelSpec:
    path = bundle_dir / MODEL_SPEC_NAME
    root = bundle_dir.resolve()
    resolved = path.resolve()
    if not resolved.is_relative_to(root) or not resolved.is_file():
        raise ModelSpecError(f"{MODEL_SPEC_NAME} must be a regular file inside the bundle")
    if resolved.stat().st_size > _MAX_SPEC_BYTES:
        raise ModelSpecError(f"{MODEL_SPEC_NAME} is larger than {_MAX_SPEC_BYTES} bytes")
    try:
        document = json.loads(resolved.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ModelSpecError(f"{MODEL_SPEC_NAME} is not valid UTF-8 JSON: {exc}") from exc
    return parse_model_spec(document)


def parse_model_spec(document: object) -> ModelSpec:
    if not isinstance(document, dict):
        raise ModelSpecError(f"{MODEL_SPEC_NAME} must be a JSON object")
    version = document.get("schema_version")
    if version != 1 or isinstance(version, bool):
        raise ModelSpecError(f"{MODEL_SPEC_NAME} schema_version must be 1")
    entrypoint = _check_command(document.get("entrypoint"), "entrypoint")
    others = document.get("entrypoints", {})
    if not isinstance(others, dict) or not set(others) <= {"evaluate", "train"}:
        raise ModelSpecError(f'{MODEL_SPEC_NAME} entrypoints may only name "evaluate" and "train"')
    commands = {
        kind: _check_command(command, f"entrypoints.{kind}") for kind, command in others.items()
    }
    inputs = document.get("inputs")
    if not isinstance(inputs, dict) or not all(
        isinstance(role, str) and role and kind in INPUT_KINDS for role, kind in inputs.items()
    ):
        raise ModelSpecError(
            f'{MODEL_SPEC_NAME} inputs must map role names to "video" or "datatable"'
        )
    outputs = document.get("outputs")
    predictions = outputs.get("predictions") if isinstance(outputs, dict) else None
    if not isinstance(predictions, dict) or predictions.get("format") != "parquet":
        raise ModelSpecError(f'{MODEL_SPEC_NAME} outputs.predictions.format must be "parquet"')
    return ModelSpec(entrypoint=entrypoint, inputs=dict(inputs), entrypoints=commands)


def _check_command(command: object, where: str) -> tuple[str, ...]:
    if (
        not isinstance(command, list)
        or len(command) < 2
        or not all(isinstance(part, str) for part in command)
    ):
        raise ModelSpecError(f"{MODEL_SPEC_NAME} {where} must be a list of at least two strings")
    if command[0] != "python":
        raise ModelSpecError(f'{MODEL_SPEC_NAME} {where}[0] must be "python"')
    if any("\x00" in part for part in command):
        raise ModelSpecError(f"{MODEL_SPEC_NAME} {where} must not contain NUL characters")
    return tuple(command)
