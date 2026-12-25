"""Carry a worker's pure function result into its fenced effect transaction."""

from __future__ import annotations

import hashlib
import json
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterator

from backend.models.automation import Function
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)


@dataclass(frozen=True)
class PrecomputedFunction:
    run_id: uuid.UUID
    as_of: datetime
    fingerprint: str
    manifest: dict[str, Any]


_current: ContextVar[PrecomputedFunction | None] = ContextVar(
    "lodge_precomputed_operation_function", default=None
)


def function_definition_fingerprint(function: Function) -> str:
    definition = function.model_dump(
        mode="json",
        include={
            "source_code",
            "settings_schema",
            "input_schema",
            "output_schema",
            "package_requirements",
        },
    )
    return hashlib.sha256(
        json.dumps(definition, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def function_input_fingerprint(
    *,
    run: OntologyOperationRun,
    operation_type: OntologyOperationTypeDefinition,
    function: Function,
    inputs: list[dict[str, Any]],
) -> str:
    value = {
        "run_id": str(run.id),
        "project_id": str(run.project_id),
        "tenant_id": str(run.tenant_id),
        "target_id": str(run.target_entity_id),
        "proposed_by": str(run.proposed_by),
        "approved_by": str(run.approved_by),
        "executed_by": str(run.executed_by),
        "parameters": run.parameters,
        "operation_type": operation_type.model_dump(mode="json"),
        "function": function.model_dump(mode="json"),
        "inputs": inputs,
    }
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


@contextmanager
def precomputed_function(value: PrecomputedFunction) -> Iterator[None]:
    token = _current.set(value)
    try:
        yield
    finally:
        _current.reset(token)


def current_precomputed_function() -> PrecomputedFunction | None:
    return _current.get()
