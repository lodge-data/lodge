"""Static ownership and UI routing contracts for ontology projections."""

from __future__ import annotations

import importlib
import json
import re
from pathlib import Path
from typing import Any

import pytest

from backend.modules.ontology.projection.contract import REVIEW_STATUSES
from backend.modules.ontology.projection.proof import (
    PROJECTION_PROOF_INVARIANTS,
    PROJECTION_TRIGGER_KINDS,
)
from backend.modules.ontology.projection.runner import DEFAULT_PROJECTION_STAGE_ORDER
from backend.modules.ontology.projection_registry import all_ontology_projectors

MANIFEST_PATH = Path(__file__).with_name("fixtures") / "projection_proof_manifest.json"
REPO_ROOT = Path(__file__).resolve().parents[4]


def _manifest() -> dict[str, Any]:
    return json.loads(MANIFEST_PATH.read_text())


@pytest.mark.unit
def test_golden_manifest_matches_projection_runtime_contract() -> None:
    for module in (
        "backend.modules.ontology.document_projectors.entity",
        "backend.modules.ontology.graph_facts.projectors",
        "backend.modules.ontology.inferred_relationships.projector_registry",
        "backend.modules.ontology.tabular_mapping.projectors.agent_entity",
        "backend.modules.ontology.tabular_mapping.projectors.entity",
    ):
        importlib.import_module(module)
    manifest = _manifest()
    assert manifest["schema"] == "lodge.ontology.projection-proof.v1"
    assert manifest["required_stage_order"] == list(DEFAULT_PROJECTION_STAGE_ORDER)
    assert manifest["required_triggers"] == sorted(PROJECTION_TRIGGER_KINDS)
    assert manifest["required_review_statuses"] == sorted(REVIEW_STATUSES)
    assert manifest["required_proof_invariants"] == sorted(
        invariant.name for invariant in PROJECTION_PROOF_INVARIANTS
    )
    assert manifest["required_projector_keys"] == sorted(
        projector.key for projector in all_ontology_projectors()
    )


@pytest.mark.unit
@pytest.mark.parametrize(
    ("manifest_key", "label"),
    [
        ("graph_write_constructor_owners", "constructor"),
        ("graph_write_service_call_owners", "service"),
    ],
)
def test_static_graph_writes_are_owned_by_guarded_services(
    manifest_key: str,
    label: str,
) -> None:
    owners: dict[str, list[str]] = _manifest()[manifest_key]
    # A class named like a graph table (a response model) constructs no row.
    pattern = re.compile(r"(?<!class )\b(" + "|".join(re.escape(name) for name in owners) + r")\(")
    offenders: list[str] = []
    for path in (REPO_ROOT / "backend").rglob("*.py"):
        relative = path.relative_to(REPO_ROOT).as_posix()
        if relative.startswith(("backend/tests/", "backend/migrations/", "backend/models/")):
            continue
        for match in pattern.finditer(path.read_text()):
            if relative not in owners[match.group(1)]:
                offenders.append(f"{relative}:{label}:{match.group(1)}")
    assert offenders == []


@pytest.mark.unit
def test_projection_trigger_entrypoints_do_not_bypass_the_runner() -> None:
    # Observation ingestion carries feed-specific trigger kinds; the starter
    # seeds a new mapping. These direct materializers are explicitly reviewed.
    allowed_tabular = {
        "backend/modules/ontology/observations/identity_corrections.py",
        "backend/modules/ontology/observations/positional.py",
        "backend/modules/tenants/self_serve_starter.py",
        "backend/modules/ontology/projection/runner.py",
        "backend/modules/ontology/semantic_fact_lift/source_sync.py",
        "backend/modules/ontology/stress_fixture/lanes.py",
        "backend/modules/ontology/stress_fixture/semantic.py",
        "backend/modules/ontology/tabular_mapping/__init__.py",
        "backend/modules/ontology/tabular_mapping/materialization/core.py",
        "backend/modules/ontology/tabular_mapping/service.py",
    }
    bypasses: list[str] = []
    direct_tabular = re.compile(r"\bmaterialize_tabular_ontology_mapping\(")
    legacy_relationship_stage = re.compile(r"['\"]relationship_projection['\"]")
    for path in (REPO_ROOT / "backend").rglob("*.py"):
        relative = path.relative_to(REPO_ROOT).as_posix()
        if relative.startswith(("backend/tests/", "backend/migrations/")):
            continue
        text = path.read_text()
        if direct_tabular.search(text) and relative not in allowed_tabular:
            bypasses.append(f"{relative}:materialize_tabular_ontology_mapping")
        if legacy_relationship_stage.search(text):
            bypasses.append(f"{relative}:relationship_projection")
        if "agent_entity_resolution" in text:
            bypasses.append(f"{relative}:agent_entity_resolution")
    assert bypasses == []


@pytest.mark.unit
def test_projection_runs_ui_route_and_api_are_linked() -> None:
    routes = _manifest()["ui_routes"]
    route_entries = (REPO_ROOT / "frontend/src/AdminRouteEntries.tsx").read_text()
    route_components = (REPO_ROOT / "frontend/src/appRouteComponents.ts").read_text()
    run_workbench = (
        REPO_ROOT / "frontend/src/modules/ontology-studio/OntologyRunWorkbench.tsx"
    ).read_text()
    run_sources = (
        REPO_ROOT / "frontend/src/modules/ontology-studio/useOntologyRunSources.ts"
    ).read_text()
    projection_inspector = (
        REPO_ROOT / "frontend/src/modules/ontology-studio/ProjectionRunInspector.tsx"
    ).read_text()
    api = (REPO_ROOT / "backend/api/admin_ontology/projection_runs/base.py").read_text()
    assert routes["component"] in route_components
    assert f'path="{routes["admin_path"]}"' in route_entries
    assert f'prefix="{routes["api_path"]}"' in api
    assert "useOntologyRunSources(" in run_workbench
    assert f"`{routes['api_path']}?" in run_sources
    assert "item.proof" in projection_inspector
