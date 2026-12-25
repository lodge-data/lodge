"""Successful typed coverage is separate from successful entity materialization."""

from __future__ import annotations

import ast
import hashlib
import inspect
import json
import uuid
from functools import lru_cache
from typing import Any

from sqlmodel import Session

from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.tabular_property_index import TabularOntologyPropertyIndexRun
from backend.modules.ontology.property_values import parsing
from backend.modules.ontology.property_values.service import property_definitions_for_project

COVERAGE_OPTION = "property_index_coverage"


@lru_cache(maxsize=1)
def _parser_fingerprint() -> str:
    # Ignore comments/formatting while including all parser helpers and constants.
    tree = ast.dump(ast.parse(inspect.getsource(parsing)), include_attributes=False)
    return hashlib.sha256(tree.encode()).hexdigest()


def coverage_inputs(
    session: Session,
    parent: TabularOntologyMaterializationRun,
    *,
    trigger_kind: str | None = None,
) -> dict[str, Any]:
    """``trigger_kind`` replaces the parent's in the hash (see ``has_compatible_baseline``)."""
    mapping = session.get(TabularOntologyMapping, parent.mapping_id)
    if mapping is None or (
        mapping.project_id != parent.project_id
        or mapping.tenant_id != parent.tenant_id
        or mapping.project_branch_id != parent.project_branch_id
        or mapping.datatable_id != parent.datatable_id
    ):
        raise ValueError("Property index mapping scope is unavailable or inconsistent")
    definitions = property_definitions_for_project(
        session, tenant_id=parent.tenant_id, project_id=parent.project_id
    )
    from backend.modules.ontology.projection.materialization_baseline import (
        semantic_materialization_options,
    )

    options = semantic_materialization_options(parent.execution_options)
    if trigger_kind is not None:
        options["trigger_kind"] = trigger_kind
    payload = {
        "mapping": mapping.mapping_config,
        "schema": mapping.schema_fingerprint,
        "options": options,
        "parser": _parser_fingerprint(),
        "definitions": [
            [name, definition.value_type, definition.enum_values, definition.value_aliases]
            for name, definition in sorted(definitions.items())
        ],
    }
    fingerprint = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()
    return {"fingerprint": fingerprint, "source_transaction_id": str(parent.source_transaction_id)}


def compatible_coverage(
    session: Session, parent: TabularOntologyMaterializationRun, inputs: dict[str, Any]
) -> bool:
    certificate = (parent.execution_options or {}).get(COVERAGE_OPTION)
    if not isinstance(certificate, dict) or certificate.get("version") != 1:
        return False
    if any(certificate.get(key) != value for key, value in inputs.items()):
        return False
    try:
        child = session.get(TabularOntologyPropertyIndexRun, uuid.UUID(certificate["child_run_id"]))
    except (KeyError, TypeError, ValueError):
        return False
    return bool(
        child is not None
        and child.materialization_run_id == parent.id
        and child.mapping_id == parent.mapping_id
        and child.project_id == parent.project_id
        and child.tenant_id == parent.tenant_id
        and child.project_branch_id == parent.project_branch_id
        and parent.status == "completed"
        and child.is_current
        and child.status == "completed"
        and child.rows_processed == child.rows_total
        and certificate.get("generation") == str(child.scratch_generation)
        and certificate.get("entity_count") == child.rows_total
    )


def has_compatible_baseline(
    session: Session, parent: TabularOntologyMaterializationRun, inputs: dict[str, Any]
) -> bool:
    baseline_id = ((parent.execution_options or {}).get("input_delta") or {}).get("baseline_run_id")
    if not baseline_id:
        return False
    try:
        baseline = session.get(TabularOntologyMaterializationRun, uuid.UUID(str(baseline_id)))
    except ValueError:
        return False
    if baseline is None or any(
        getattr(baseline, field) != getattr(parent, field)
        for field in ("mapping_id", "project_id", "tenant_id", "project_branch_id", "datatable_id")
    ):
        return False
    from backend.modules.ontology.projection.materialization_baseline import (
        semantic_materialization_options,
    )

    # Certificates hash the trigger kind, which names the requester and not
    # the index content: compare as if the parent had the baseline's trigger.
    baseline_trigger = semantic_materialization_options(baseline.execution_options)["trigger_kind"]
    if semantic_materialization_options(parent.execution_options)["trigger_kind"] != (
        baseline_trigger
    ):
        inputs = coverage_inputs(session, parent, trigger_kind=baseline_trigger)
    return compatible_coverage(
        session, baseline, {**inputs, "source_transaction_id": str(baseline.source_transaction_id)}
    )


def publish_coverage(session: Session, child: TabularOntologyPropertyIndexRun) -> None:
    """Called under the parent-first success fence, in the same graph-release commit."""
    from backend.modules.ontology.tabular_mapping.property_index_work import work_manifest

    parent = session.get(TabularOntologyMaterializationRun, child.materialization_run_id)
    if parent is None:
        raise ValueError("Property index parent is missing")
    manifest = work_manifest(parent)
    if manifest is None or not child.is_current:
        return
    if (parent.execution_options or {}).get("graph_refresh_after_property_index", {}).get(
        "state"
    ) == "superseded":
        return
    if child.status != "completed" or child.rows_processed != child.rows_total:
        raise ValueError("Incomplete property indexing cannot publish coverage")
    inputs = coverage_inputs(session, parent)
    if manifest.get("coverage_inputs") != inputs or manifest.get("generation") != str(
        child.scratch_generation
    ):
        raise ValueError(
            "Property index definition or selection changed; full coverage repair is required"
        )
    parent.execution_options = {
        **(parent.execution_options or {}),
        COVERAGE_OPTION: {
            "version": 1,
            **inputs,
            "child_run_id": str(child.id),
            "generation": str(child.scratch_generation),
            "entity_count": child.rows_total,
        },
    }
    session.add(parent)
