from typing import Any

from backend.modules.ontology.e2e_scale.gates import gate_failures
from backend.modules.ontology.stress_fixture import STRESS_AUTHOR


def test_e2e_scale_harness_reports_resolution_audit_run_failures() -> None:
    failures = gate_failures(
        audit={
            "gate_status": "pass",
            "findings": [],
            "resolution": {
                "invalid_contracts": {"invalid_contracts": 2},
                "active_entity_types_without_latest_run": [
                    {
                        "entity_type_name": "clinical_condition",
                        "active_entities": 869,
                        "contract_strategy": "deterministic_only",
                    }
                ],
                "latest_runs_by_type": [
                    {
                        "entity_type_name": "publication",
                        "status": "failed",
                        "contract_strategy": "probabilistic_auto",
                        "engine": "sql_blocked_heuristic",
                        "counts": {
                            "review": 10,
                            "candidate_pairs_considered": 12,
                            "candidates_generated": 4,
                        },
                        "qa_sample_size": 50,
                        "metadata_json": {
                            "scoring_backend": "sql_blocked_heuristic",
                            "activation_gate": {"status": "fail", "blocked": True},
                            "candidate_summary": {
                                "hard_identifier": {
                                    "candidate_pairs_truncated": True,
                                },
                                "composite_key": {
                                    "candidate_pairs_truncated": True,
                                },
                                "probabilistic": {
                                    "candidate_pairs_truncated": True,
                                },
                            },
                        },
                    }
                ],
            },
        },
        resolution=[],
        baseline_counts={},
        active_counts={STRESS_AUTHOR: 1},
        expected_counts={STRESS_AUTHOR: 1},
        projection_validation=_passing_projection(),
    )

    assert failures == [
        "resolution audit has 2 invalid active contract(s)",
        "clinical_condition has 869 active entities but no latest "
        "contract-backed resolution run",
        "publication latest resolution audit run status is 'failed'",
        "publication latest resolution audit activation gate failed",
        "publication latest resolution audit review band is 10/12 of scored pairs, "
        "above the 75% review-band gate-fail line",
        "publication latest resolution audit hard_identifier candidate pairs were truncated",
        "publication latest resolution audit composite_key candidate pairs were truncated",
        "publication latest resolution audit probabilistic candidate pairs were truncated",
        "publication latest probabilistic resolution audit used "
        "'sql_blocked_heuristic' instead of one of "
        "['learned_cross_encoder', 'llm_judge', 'probabilistic_fs']",
    ]


def test_e2e_scale_harness_accepts_llm_judge_resolution_backend() -> None:
    # llm_judge is a scalable categorical adjudicator (the M3 reranker's stand-in),
    # so a probabilistic run that scored with it clears the backend gate.
    failures = gate_failures(
        audit={
            "gate_status": "pass",
            "findings": [],
            "resolution": {
                "latest_runs_by_type": [
                    {
                        "entity_type_name": "organization",
                        "status": "completed",
                        "contract_strategy": "probabilistic_auto",
                        "engine": "llm_judge",
                        "counts": {"review": 0},
                        "qa_sample_size": 50,
                        "metadata_json": {
                            "scoring_backend": "llm_judge",
                            "activation_gate": {"status": "pass", "blocked": False},
                            "candidate_summary": {
                                "probabilistic": {
                                    "scoring_backend": "llm_judge",
                                },
                            },
                        },
                    }
                ],
            },
        },
        resolution=[],
        baseline_counts={},
        active_counts={STRESS_AUTHOR: 1},
        expected_counts={STRESS_AUTHOR: 1},
        projection_validation=_passing_projection(),
    )

    assert failures == []


def test_e2e_scale_harness_fails_active_probabilistic_run_without_gate() -> None:
    failures = gate_failures(
        audit={
            "gate_status": "pass",
            "findings": [],
            "resolution": {
                "latest_runs_by_type": [
                    {
                        "entity_type_name": "organization",
                        "status": "completed",
                        "contract_strategy": "probabilistic_auto",
                        "engine": "llm_judge",
                        "counts": {
                            "review": 0,
                            "candidate_pairs_considered": 12,
                            "candidates_generated": 4,
                            "auto_merge": 2,
                        },
                        "qa_sample_size": 50,
                        "metadata_json": {
                            "scoring_backend": "llm_judge",
                            "activation_gate": {
                                "status": "not_configured",
                                "blocked": False,
                                "config": {},
                            },
                            "candidate_summary": {
                                "probabilistic": {
                                    "candidate_pairs": 12,
                                    "scoring_backend": "llm_judge",
                                },
                            },
                        },
                    }
                ],
            },
        },
        resolution=[],
        baseline_counts={},
        active_counts={STRESS_AUTHOR: 1},
        expected_counts={STRESS_AUTHOR: 1},
        projection_validation=_passing_projection(),
    )

    assert failures == [
        "organization latest probabilistic resolution audit has "
        "candidate or decision activity without a configured activation gate"
    ]


def test_e2e_scale_harness_allows_zero_activity_probabilistic_run_without_gate() -> None:
    failures = gate_failures(
        audit={
            "gate_status": "pass",
            "findings": [],
            "resolution": {
                "latest_runs_by_type": [
                    {
                        "entity_type_name": "organization",
                        "status": "completed",
                        "contract_strategy": "probabilistic_auto",
                        "engine": "llm_judge",
                        "counts": {
                            "entities_scanned": 3,
                            "review": 0,
                            "candidate_pairs_considered": 0,
                            "candidates_generated": 0,
                            "auto_merge": 0,
                        },
                        "qa_sample_size": 50,
                        "metadata_json": {
                            "scoring_backend": "llm_judge",
                            "activation_gate": {
                                "status": "not_configured",
                                "blocked": False,
                                "config": {},
                            },
                            "candidate_summary": {
                                "probabilistic": {
                                    "candidate_pairs": 0,
                                    "scoring_backend": "llm_judge",
                                },
                            },
                        },
                    }
                ],
            },
        },
        resolution=[],
        baseline_counts={},
        active_counts={STRESS_AUTHOR: 1},
        expected_counts={STRESS_AUTHOR: 1},
        projection_validation=_passing_projection(),
    )

    assert failures == []


def _passing_projection() -> dict[str, Any]:
    return {
        "node_count": 1,
        "expected_node_count": 1,
        "edge_count": 2,
        "expected_edge_count": 2,
        "fresh": True,
        "active_entity_graph_revision_id": "same",
        "expected_active_entity_graph_revision_id": "same",
    }
