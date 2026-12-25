"""Closed inventory of actors admitted through the batch-worker rollout fence."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
FENCED_QUEUES = frozenset(
    {
        "asset_graph",
        "connectors",
        "entity_resolution",
        "modeling",
        "ontology_extraction",
        "ontology_facets",
        "ontology_summary",
        "tabular_materialization",
    }
)


@dataclass(frozen=True)
class ActorPolicy:
    queue: str
    interruption: str
    verification: str
    proof_helper: str | None = None
    gap: str | None = None


def verified(queue: str, interruption: str, proof_helper: str) -> ActorPolicy:
    return ActorPolicy(queue, interruption, "verified", proof_helper=proof_helper)


def known_gap(queue: str, interruption: str, gap: str) -> ActorPolicy:
    return ActorPolicy(queue, interruption, "known_gap", gap=gap)


POLICIES = {
    "backend/workers/app_build.py:build_public_app": verified(
        "connectors",
        "terminal_failure",
        "backend/tests/api/agent/test_mcp_app_publication_builds.py::test_interrupted_build_records_failure",
    ),
    "backend/workers/documents/file_upload.py:finalize_file_upload": verified(
        "connectors",
        "fenced_resume_requeue",
        "backend/tests/api/apps/test_file_upload_finalization.py::test_interrupted_actor_hands_its_owned_upload_back_to_recovery",
    ),
    "backend/workers/documents/file_promotion.py:promote_saved_file": verified(
        "connectors",
        "terminal_failure",
        "backend/tests/api/apps/test_deferred_file_promotion.py::test_interrupted_worker_records_a_retryable_failure",
    ),
    "backend/workers/asset_graph.py:drain_asset_graph_queue": known_gap(
        "asset_graph",
        "fenced_resume_requeue",
        "retry rows have no atomic tokenized claim or fenced terminal write",
    ),
    "backend/workers/model_bundle_jobs.py:run_model_bundle_job": verified(
        "modeling",
        "fenced_resume_requeue",
        "backend/tests/api/modeling/test_model_bundle_jobs.py::test_an_interrupted_actor_hands_its_job_back_to_recovery",
    ),
    "backend/workers/entity_resolution.py:run_entity_resolution_actor": verified(
        "entity_resolution",
        "fenced_resume_requeue",
        "backend/tests/unit/ontology/test_resolution_interrupt_recovery.py::test_actor_interrupt_hands_owned_run_back_to_queue",
    ),
    "backend/workers/entity_source_extraction.py:extract_entity_source_facts_actor": known_gap(
        "ontology_extraction",
        "terminal_failure",
        "Interrupt bypasses Exception handling and per-link replay is not proven idempotent",
    ),
    "backend/workers/ontology_extraction.py:run_extraction_batch_actor": verified(
        "ontology_extraction",
        "fenced_resume_requeue",
        "backend/tests/unit/ontology/test_ontology_extraction_recovery.py::test_actor_shutdown_leaves_stale_batch_for_one_reserved_recovery",
    ),
    "backend/workers/ontology_summary.py:refresh_summary_projection": verified(
        "ontology_summary",
        "idempotent_retry",
        "backend/tests/unit/admin/test_summary_lease_release.py::test_summary_projection_shutdown_releases_lease_for_scheduled_retry",
    ),
    "backend/workers/summary_integrity.py:verify_summary_integrity": verified(
        "ontology_summary",
        "idempotent_retry",
        "backend/tests/unit/misc/test_summary_integrity.py::test_interrupted_worker_releases_lease_and_next_read_requeues",
    ),
    "backend/workers/property_facet_summary.py:refresh_property_facet_summary_actor": verified(
        "ontology_facets",
        "idempotent_retry",
        "backend/tests/unit/ontology/test_property_facet_summary_worker.py::test_actor_retry_after_interruption_recomputes_without_partial_state",
    ),
    "backend/workers/ingest.py:process_upload": known_gap(
        "connectors",
        "terminal_failure",
        "staging consumption has no atomic ownership or unknown-outcome terminal fence",
    ),
    "backend/workers/ingest.py:process_datatable_upload": known_gap(
        "connectors",
        "terminal_failure",
        "staging consumption has no atomic ownership or terminal immutability",
    ),
    "backend/workers/ingest.py:process_bulk_upload": known_gap(
        "connectors",
        "terminal_failure",
        "bulk processing lacks per-file durable checkpoints and terminal fencing",
    ),
    "backend/workers/ingest.py:process_connector_sync": known_gap(
        "connectors",
        "fenced_resume_requeue",
        "delegated retry path lacks direct Shutdown and TimeLimit actor proof",
    ),
    "backend/workers/ingest.py:compute_connector_preview": known_gap(
        "connectors",
        "idempotent_retry",
        "read-only preview has no durable claim or recovery after interruption",
    ),
    "backend/workers/ingest.py:compact_datatable_actor": known_gap(
        "connectors",
        "idempotent_retry",
        "Dramatiq retries are not a durable status or direct interruption proof",
    ),
    "backend/workers/model_deployment_costs.py:reconcile_model_deployment_cost": known_gap(
        "modeling",
        "provider_reconciliation",
        "provider poll interruption and bounded retry behavior lack direct proof",
    ),
    "backend/workers/model_deployments.py:provision_model_deployment": known_gap(
        "modeling",
        "provider_reconciliation",
        "provider acceptance before local commit lacks direct interruption reconciliation proof",
    ),
    "backend/workers/model_deployments.py:reconcile_model_deployment": known_gap(
        "modeling",
        "provider_reconciliation",
        "transient provider observation failure terminal policy lacks direct proof",
    ),
    "backend/workers/model_deployments.py:stop_model_deployment": known_gap(
        "modeling",
        "provider_reconciliation",
        "provider delete unknown outcome lacks Shutdown and TimeLimit reconciliation proof",
    ),
    "backend/workers/model_inference_recovery.py:recover_admitted_inference": known_gap(
        "modeling",
        "provider_reconciliation",
        "admitted provider request recovery lacks direct interruption proof",
    ),
    "backend/workers/model_inference_recovery.py:fail_abandoned_inference": known_gap(
        "modeling",
        "terminal_failure",
        "terminal failure write lacks duplicate and interruption immutability proof",
    ),
    "backend/workers/model_run_costs.py:reconcile_model_run_cost": known_gap(
        "modeling",
        "provider_reconciliation",
        "provider billing observation lacks direct interruption and retry proof",
    ),
    "backend/workers/modeling.py:submit_model_run": verified(
        "modeling",
        "provider_reconciliation",
        "backend/tests/integration/modeling/test_model_run_provider_reconciliation.py::test_submit_interrupt_hands_ambiguous_provider_outcome_to_reconciliation",
    ),
    "backend/workers/modeling.py:reconcile_model_run": verified(
        "modeling",
        "provider_reconciliation",
        "backend/tests/integration/modeling/test_model_run_provider_reconciliation.py::test_reconcile_interrupt_preserves_live_run_and_hands_off_without_spending_retry_budget",
    ),
    "backend/workers/tabular_mapping_purge.py:run_tabular_mapping_purge_actor": verified(
        "tabular_materialization",
        "terminal_failure",
        "backend/tests/unit/tabular/test_tabular_rollout_shutdown.py::test_mapping_purge_shutdown_persists_terminal_interruption",
    ),
    "backend/workers/tabular_materialization_actor.py:run_tabular_materialization_actor": verified(
        "tabular_materialization",
        "fenced_resume_requeue",
        "backend/tests/unit/tabular/test_tabular_rollout_shutdown.py::test_materialization_shutdown_hands_the_owned_run_back",
    ),
    "backend/workers/tabular_property_index.py:run_tabular_property_index_actor": verified(
        "tabular_materialization",
        "terminal_failure",
        "backend/tests/unit/tabular/test_tabular_rollout_shutdown.py::test_property_index_shutdown_persists_terminal_interruption",
    ),
}


def _fenced_actors() -> dict[str, str]:
    actors: dict[str, str] = {}
    for path in sorted((REPO_ROOT / "backend/workers").rglob("*.py")):
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for decorator in node.decorator_list:
                if not isinstance(decorator, ast.Call):
                    continue
                if not isinstance(decorator.func, ast.Attribute) or decorator.func.attr != "actor":
                    continue
                options = {keyword.arg: keyword.value for keyword in decorator.keywords}
                queue_node = options.get("queue_name")
                if (
                    not isinstance(queue_node, ast.Constant)
                    or queue_node.value not in FENCED_QUEUES
                ):
                    continue
                key = f"{path.relative_to(REPO_ROOT)}:{node.name}"
                actors[key] = str(queue_node.value)
    return actors


def _qualified_test_names(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(), filename=str(path))
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            names.add(node.name)
        elif isinstance(node, ast.ClassDef):
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    names.add(f"{node.name}.{child.name}")
    return names


def test_every_fenced_actor_has_one_explicit_interruption_policy() -> None:
    actual = _fenced_actors()
    assert set(actual) == set(POLICIES), (
        f"unregistered actors={sorted(set(actual) - set(POLICIES))}; "
        f"stale policies={sorted(set(POLICIES) - set(actual))}"
    )
    assert len(actual) == 29
    assert all(actual[key] == policy.queue for key, policy in POLICIES.items())
    assert {policy.interruption for policy in POLICIES.values()} <= {
        "fenced_resume_requeue",
        "terminal_failure",
        "provider_reconciliation",
        "idempotent_retry",
    }
    assert {policy.verification for policy in POLICIES.values()} <= {"verified", "known_gap"}


def test_verified_policies_have_proof_and_known_gaps_are_explicit() -> None:
    for actor, policy in POLICIES.items():
        if policy.verification == "known_gap":
            assert policy.proof_helper is None, f"{actor} must not cite cosmetic proof"
            assert policy.gap and len(policy.gap) >= 20, f"{actor} needs an exact reviewed gap"
            continue
        assert policy.gap is None
        assert policy.proof_helper is not None
        relative_path, test_name = policy.proof_helper.split("::", 1)
        path = REPO_ROOT / relative_path
        assert path.is_file(), f"{actor} proof file is missing: {relative_path}"
        assert test_name in _qualified_test_names(path), (
            f"{actor} proof helper is missing: {policy.proof_helper}"
        )
