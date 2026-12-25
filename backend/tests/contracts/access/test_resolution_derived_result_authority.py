"""Copied M2 outcomes retain their original input floor at each disclosure boundary."""

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract
ROOT = Path(__file__).resolve().parents[3]


def _function(path, name):
    tree = ast.parse((ROOT / path).read_text())
    return next(
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
    )


def _calls(node, name):
    return sorted(
        child.lineno
        for child in ast.walk(node)
        if isinstance(child, ast.Call)
        and isinstance(child.func, ast.Name)
        and child.func.id == name
    )


@pytest.mark.parametrize(
    "path,function,guard,payload",
    [
        (
            "api/admin_entity/resolution.py",
            "list_resolution_decisions",
            "require_decision_model_reads",
            "_decision_to_read",
        ),
        (
            "api/admin_entity/resolution.py",
            "list_resolution_decisions",
            "require_candidate_model_reads",
            "_decision_to_read",
        ),
        (
            "api/admin_entity/resolution.py",
            "get_decision_history",
            "require_history_model_reads",
            "_history_to_read",
        ),
        (
            "api/admin_entity/resolution.py",
            "reject_resolution_decision",
            "committed_review_receipt",
            "_decision_to_read",
        ),
        (
            "api/admin_entity/resolution.py",
            "accept_resolution_decision",
            "committed_review_receipt",
            "_decision_to_read",
        ),
        (
            "api/admin_entity/resolution_specialization.py",
            "specialize_resolution_decision",
            "committed_review_receipt",
            "_decision_to_read",
        ),
        (
            "core/agent/ontology_workspace/resolution_reads.py",
            "_list_resolution_decisions",
            "require_decision_model_reads",
            "_disclosed_decision_rows",
        ),
    ],
)
def test_derived_payload_is_enclosed_by_current_original_run_checks(path, function, guard, payload):
    node = _function(path, function)
    checks = _calls(node, guard)
    disclosures = _calls(node, payload)
    assert len(checks) >= 2 and disclosures
    assert checks[0] < min(disclosures) <= max(disclosures) < checks[-1]


def test_review_links_and_retained_origins_use_the_same_original_run_boundary():
    path = "modules/ontology/identity_resolution/decision_result_access.py"
    for function in ("require_decision_model_reads", "require_history_model_reads"):
        node = _function(path, function)
        assert _calls(node, "read_model_origin") and _calls(node, "_origin_run")
        assert _calls(node, "require_resolution_run_model_reads")
    assert _calls(
        _function(path, "require_candidate_model_reads"), "require_resolution_run_model_reads"
    )
    assert _calls(_function(path, "require_proposal_model_reads"), "require_decision_model_reads")


def test_decision_statistics_admit_the_complete_scoped_population_before_and_after_aggregation():
    node = _function("api/admin_entity/resolution.py", "resolution_decision_stats")
    checks = _calls(node, "require_project_decision_model_reads")
    aggregate = _calls(node, "decision_stats")
    assert len(checks) == 2 and checks[0] < aggregate[0] < checks[1]
    node = _function(
        "modules/ontology/identity_resolution/decision_result_access.py",
        "require_project_decision_model_reads",
    )
    assert _calls(node, "require_decision_model_reads")


def test_correction_export_checks_population_pages_and_stream_disclosure():
    path = "api/admin_entity/resolution_corrections.py"
    for function in ("export_resolution_corrections", "_iter_corrections"):
        node = _function(path, function)
        assert _calls(node, "_correction_pages") and _calls(node, "_require_model_export")
    node = _function(path, "_require_model_export")
    call = next(
        child
        for child in ast.walk(node)
        if isinstance(child, ast.Call)
        and isinstance(child.func, ast.Name)
        and child.func.id == "require_decision_model_reads"
    )
    assert any(
        keyword.arg == "operation" and ast.literal_eval(keyword.value) == "export"
        for keyword in call.keywords
    )
    for function, guard, serialize in (
        ("_decision_pages", "require_decision_model_reads", "_export_row"),
        (
            "_specialization_pages",
            "require_proposal_model_reads",
            "_export_specialization_correction",
        ),
    ):
        node = _function(path, function)
        assert min(_calls(node, guard)) < min(_calls(node, serialize))
        assert max(_calls(node, serialize)) < max(_calls(node, "_require_model_export"))


def test_managed_events_use_the_conservative_operational_projection():
    path = "modules/ontology/identity_resolution/runs/run_events.py"
    node = _function(path, "publish_resolution_run_terminal_event")
    assert _calls(node, "is_model_run")
    calls = [
        child
        for child in ast.walk(node)
        if isinstance(child, ast.Call)
        and isinstance(child.func, ast.Name)
        and child.func.id == "resolution_run_event_payload"
    ]
    assert len(calls) == 1 and any(key.arg == "operational_only" for key in calls[0].keywords)
    assert _calls(_function(path, "resolution_run_event_payload"), "operational_run_fields")


def test_canonical_decision_writer_stamps_and_public_serializers_omit_internal_origin():
    writer = "modules/ontology/identity_resolution/decisions/decisions.py"
    assert _calls(_function(writer, "_write_candidate_decision_batch"), "model_origin_for_run")
    for path, name in (
        ("api/admin_entity/resolution_serialization.py", "_decision_to_read"),
        ("api/admin_entity/resolution_serialization.py", "_history_to_read"),
        ("api/admin_entity/resolution_corrections.py", "_export_row"),
    ):
        assert _calls(_function(path, name), "public_result_metadata")


def test_review_receipt_catches_only_the_purpose_specific_result_refusal():
    node = _function("api/admin_entity/resolution_review_disclosure.py", "committed_review_receipt")
    handlers = [item for item in ast.walk(node) if isinstance(item, ast.ExceptHandler)]
    assert len(handlers) == 1 and isinstance(handlers[0].type, ast.Name)
    assert handlers[0].type.id == "ModelResultWithheld"
    assert _calls(node, "require_decision_model_reads")
