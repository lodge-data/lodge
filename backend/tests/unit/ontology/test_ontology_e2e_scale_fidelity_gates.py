import inspect

from backend.modules.ontology.e2e_scale.gates import gate_failures
from backend.modules.ontology.e2e_scale.resolution_fidelity import (
    resolution_fidelity_validation,
)
from backend.modules.ontology.stress_fixture import STRESS_AUTHOR


def test_resolution_fidelity_claim_scope_matches_source_batch_index() -> None:
    source = inspect.getsource(resolution_fidelity_validation)

    assert "claim.metadata_json ? 'batch_tag'" in source
    assert "claim.metadata_json->>'batch_tag' = :batch_tag" in source


def test_e2e_scale_harness_reports_resolution_fidelity_failures() -> None:
    failures = gate_failures(
        audit={"gate_status": "pass", "findings": []},
        resolution=[],
        baseline_counts={},
        active_counts={STRESS_AUTHOR: 1},
        expected_counts={STRESS_AUTHOR: 1},
        projection_validation={
            "node_count": 1,
            "expected_node_count": 1,
            "edge_count": 2,
            "expected_edge_count": 2,
            "fresh": True,
            "active_entity_graph_revision_id": "same",
            "expected_active_entity_graph_revision_id": "same",
        },
        resolution_fidelity_validation={
            "enabled": True,
            "split_hard_identifier_groups": 2,
            "canonical_hard_identifier_conflicts": 3,
            "split_probabilistic_auto_groups": 4,
            "overmerged_probabilistic_review_groups": 5,
            "cross_group_probabilistic_canonical_clusters": 6,
            "unmerged_pseudonym_author_groups": 7,
            "degenerate_name_pseudonym_author_groups": 8,
            "merged_probabilistic_pseudonym_groups": 9,
        },
    )

    assert failures == [
        "current resolution fidelity has 2 split hard-identifier group(s)",
        "current resolution fidelity has 3 canonical hard-identifier conflict(s)",
        "current resolution fidelity has 4 split probabilistic auto-merge group(s)",
        "current resolution fidelity has 5 overmerged probabilistic review group(s)",
        "current resolution fidelity has 6 cross-group probabilistic canonical cluster(s)",
        "current resolution fidelity has 7 unmerged pseudonym author group(s); "
        "hard-identifier pseudonym recall must merge every group",
        "current resolution fidelity has 8 pseudonym author group(s) without "
        "fully distinct member names; the pseudonym fixture shape regressed",
        "current resolution fidelity has 9 merged probabilistic pseudonym "
        "group(s); weak-identifier-only pairs with disjoint names must not merge",
    ]


def test_resolution_fidelity_gate_passes_with_clean_pseudonym_groups() -> None:
    failures = gate_failures(
        audit={"gate_status": "pass", "findings": []},
        resolution=[],
        baseline_counts={},
        active_counts={STRESS_AUTHOR: 1},
        expected_counts={STRESS_AUTHOR: 1},
        projection_validation={
            "node_count": 1,
            "expected_node_count": 1,
            "edge_count": 2,
            "expected_edge_count": 2,
            "fresh": True,
            "active_entity_graph_revision_id": "same",
            "expected_active_entity_graph_revision_id": "same",
        },
        resolution_fidelity_validation={
            "enabled": True,
            "pseudonym_author_groups": 10,
            "unmerged_pseudonym_author_groups": 0,
            "degenerate_name_pseudonym_author_groups": 0,
            "probabilistic_pseudonym_groups": 4,
            "merged_probabilistic_pseudonym_groups": 0,
        },
    )

    assert failures == []
