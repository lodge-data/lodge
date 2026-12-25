"""Resolution findings for ontology E2E audits."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    EntityGraphRevision,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit.resolution import (
    active_revision,
    add_resolution_findings,
    add_revision_findings,
)


def test_resolution_audit_flags_latest_run_activation_gate_failure() -> None:
    findings: list[dict[str, Any]] = []

    add_resolution_findings(
        findings,
        {
            "invalid_contracts": {"invalid_contracts": 0},
            "latest_runs_by_type": [
                {
                    "entity_type_name": "derived_trial_evidence_record",
                    "status": "completed",
                    "counts": {},
                    "metadata_json": {
                        "activation_gate": {
                            "status": "fail",
                            "blocked": True,
                            "reasons": ["largest_duplicate_block exceeded max"],
                        }
                    },
                    "qa_sample_size": 0,
                }
            ],
        },
    )

    assert findings == [
        {
            "severity": "error",
            "code": "resolution_activation_gate_failed",
            "message": "Latest entity-resolution run failed its activation gate.",
            "entity_type": "derived_trial_evidence_record",
            "reasons": ["largest_duplicate_block exceeded max"],
        }
    ]


def test_resolution_audit_active_revision_uses_project_pointer(
    db_session: Session,
    project: Project,
) -> None:
    orphan_inactive = EntityGraphRevision(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=2,
        status="inactive",
        source_kind="test",
    )
    pointed_active = EntityGraphRevision(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_ACTIVE,
        source_kind="test",
    )
    db_session.add_all([orphan_inactive, pointed_active])
    db_session.commit()

    assert active_revision(db_session, project) is None

    project.active_entity_graph_revision_id = pointed_active.id
    db_session.add(project)
    db_session.commit()

    assert active_revision(db_session, project).id == pointed_active.id


def test_resolution_audit_active_revision_rejects_inactive_project_pointer(
    db_session: Session,
    project: Project,
) -> None:
    revision = EntityGraphRevision(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status="draft",
        source_kind="test",
    )
    project.active_entity_graph_revision_id = revision.id
    db_session.add_all([revision, project])
    db_session.commit()

    assert active_revision(db_session, project) is None


def test_revision_audit_reports_inactive_project_pointer_as_diagnostic(
    db_session: Session,
    project: Project,
) -> None:
    revision = EntityGraphRevision(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status="inactive",
        source_kind="test",
    )
    project.active_entity_graph_revision_id = revision.id
    db_session.add_all([revision, project])
    db_session.commit()

    findings: list[dict[str, Any]] = []
    add_revision_findings(findings, project, active_revision(db_session, project))

    assert findings == [
        {
            "severity": "error",
            "code": "missing_active_entity_graph_revision",
            "message": "Project has no active entity graph revision.",
            "project_pointer": str(revision.id),
        }
    ]


def test_resolution_audit_flags_latest_run_status_failure() -> None:
    findings: list[dict[str, Any]] = []

    add_resolution_findings(
        findings,
        {
            "invalid_contracts": {"invalid_contracts": 0},
            "latest_runs_by_type": [
                {
                    "entity_type_name": "publication",
                    "status": "failed",
                    "counts": {},
                    "metadata_json": {},
                    "qa_sample_size": 0,
                }
            ],
        },
    )

    assert findings == [
        {
            "severity": "error",
            "code": "resolution_latest_run_not_completed",
            "message": "Latest entity-resolution run did not complete.",
            "entity_type": "publication",
            "status": "failed",
        }
    ]


def test_resolution_audit_flags_unbounded_candidate_storage() -> None:
    findings: list[dict[str, Any]] = []

    add_resolution_findings(
        findings,
        {
            "invalid_contracts": {"invalid_contracts": 0},
            "latest_runs_by_type": [
                {
                    "entity_type_name": "organization",
                    "status": "completed",
                    "counts": {
                        "candidates_stored": 50_000,
                        "review_samples_stored": 200,
                    },
                    "metadata_json": {
                        "candidate_summary": {
                            "candidate_storage": {
                                "retained": 50_000,
                            }
                        }
                    },
                    "qa_sample_size": 200,
                    "candidate_storage_policy": {
                        "mode": "aggregate_first",
                        "retain_actions": ["review"],
                    },
                }
            ],
        },
    )

    assert findings == [
        {
            "severity": "error",
            "code": "resolution_candidate_storage_exceeds_review_band",
            "message": (
                "Latest resolution run persisted candidates beyond the review "
                "band (non-review candidates leaked into storage)."
            ),
            "entity_type": "organization",
            "candidates_stored": 50_000,
            "review_samples_stored": 200,
        }
    ]


def test_resolution_audit_flags_candidate_storage_accounting_mismatch() -> None:
    findings: list[dict[str, Any]] = []

    add_resolution_findings(
        findings,
        {
            "invalid_contracts": {"invalid_contracts": 0},
            "latest_runs_by_type": [
                {
                    "entity_type_name": "publication",
                    "status": "completed",
                    "counts": {
                        "candidates_stored": 12,
                        "review_samples_stored": 12,
                    },
                    "metadata_json": {
                        "candidate_summary": {
                            "candidate_storage": {
                                "retained": 8,
                            }
                        }
                    },
                    "qa_sample_size": 20,
                    "candidate_storage_policy": {
                        "mode": "aggregate_first",
                    },
                }
            ],
        },
    )

    assert findings == [
        {
            "severity": "error",
            "code": "resolution_candidate_storage_count_mismatch",
            "message": (
                "Latest resolution run retained candidate count does not match "
                "stored candidate count."
            ),
            "entity_type": "publication",
            "retained_candidates": 8,
            "candidates_stored": 12,
        }
    ]


def test_resolution_audit_flags_non_aggregate_candidate_storage_policy() -> None:
    findings: list[dict[str, Any]] = []

    add_resolution_findings(
        findings,
        {
            "invalid_contracts": {"invalid_contracts": 0},
            "latest_runs_by_type": [
                {
                    "entity_type_name": "author",
                    "status": "completed",
                    "counts": {},
                    "metadata_json": {
                        "candidate_summary": {
                            "candidate_storage": {
                                "retained": 0,
                            }
                        }
                    },
                    "qa_sample_size": 200,
                    "candidate_storage_policy": {
                        "mode": "full_pairs",
                    },
                }
            ],
        },
    )

    assert findings == [
        {
            "severity": "error",
            "code": "resolution_candidate_storage_policy_not_aggregate_first",
            "message": ("Latest resolution run used a non-aggregate candidate storage policy."),
            "entity_type": "author",
            "mode": "full_pairs",
        }
    ]


def test_resolution_audit_does_not_flag_large_review_queue_as_cap_violation() -> None:
    # review_samples_stored far above qa_sample_size is NOT an error any more:
    # review candidates are never capped. With no candidate_pairs_considered to
    # judge calibration, there is nothing to flag.
    findings: list[dict[str, Any]] = []

    add_resolution_findings(
        findings,
        {
            "invalid_contracts": {"invalid_contracts": 0},
            "latest_runs_by_type": [
                {
                    "entity_type_name": "organization",
                    "status": "completed",
                    "counts": {
                        "candidates_stored": 25,
                        "review_samples_stored": 25,
                        "review": 25,
                    },
                    "metadata_json": {
                        "candidate_summary": {
                            "candidate_storage": {
                                "retained": 25,
                            }
                        }
                    },
                    "qa_sample_size": 10,
                    "candidate_storage_policy": {
                        "mode": "aggregate_first",
                    },
                }
            ],
        },
    )

    codes = {f["code"] for f in findings}
    assert "resolution_review_samples_exceed_qa_sample_size" not in codes
    assert "resolution_review_band_anomalous" not in codes


def test_resolution_audit_flags_anomalous_review_band_fraction() -> None:
    # A review band that is a large share of all scored pairs is a calibration
    # anomaly (warning) -- recalibrate/retrain -- never a silent drop.
    findings: list[dict[str, Any]] = []

    add_resolution_findings(
        findings,
        {
            "invalid_contracts": {"invalid_contracts": 0},
            "latest_runs_by_type": [
                {
                    "entity_type_name": "organization",
                    "status": "completed",
                    "counts": {
                        "candidates_stored": 800,
                        "review_samples_stored": 800,
                        "review": 800,
                        "candidate_pairs_considered": 1000,
                    },
                    "metadata_json": {
                        "candidate_summary": {
                            "candidate_storage": {
                                "retained": 800,
                            }
                        }
                    },
                    "qa_sample_size": 10,
                    "candidate_storage_policy": {
                        "mode": "aggregate_first",
                    },
                }
            ],
        },
    )

    anomaly = [f for f in findings if f["code"] == "resolution_review_band_anomalous"]
    assert len(anomaly) == 1
    assert anomaly[0]["severity"] == "warning"
    assert anomaly[0]["review"] == 800
    assert anomaly[0]["candidate_pairs_considered"] == 1000


def test_resolution_audit_flags_actionable_duplicate_identifier_blocks() -> None:
    findings: list[dict[str, Any]] = []
    actionable_block = {
        "entity_type": "author",
        "namespace": "orcid",
        "resolution_risk": "entity_unique_duplicate_block",
        "duplicate_blocks": 1,
        "duplicate_entities": 2,
        "largest_block": 2,
    }

    add_resolution_findings(
        findings,
        {
            "invalid_contracts": {"invalid_contracts": 0},
            "duplicate_identifier_blocks_top": [
                actionable_block,
                {
                    "entity_type": "authorship",
                    "namespace": "openalex_work_id",
                    "resolution_risk": "contextual_or_composite_identifier",
                    "composite_key_status": "covered_by_unique_composite_key",
                    "duplicate_blocks": 100,
                    "duplicate_entities": 500,
                },
            ],
            "actionable_duplicate_identifier_blocks": {
                "actionable_blocks": 1,
                "actionable_entities": 2,
                "top": [actionable_block],
            },
            "latest_runs_by_type": [],
        },
    )

    assert findings == [
        {
            "severity": "error",
            "code": "actionable_duplicate_identifier_blocks",
            "message": (
                "Duplicate identifier claims remain in contract-governed entity-unique "
                "or unresolved composite-key paths."
            ),
            "actionable_blocks": 1,
            "actionable_entities": 2,
            "details": [actionable_block],
        }
    ]


def test_resolution_audit_uses_full_actionable_duplicate_summary() -> None:
    findings: list[dict[str, Any]] = []
    hidden_actionable_block = {
        "entity_type": "author",
        "namespace": "orcid",
        "resolution_risk": "entity_unique_duplicate_block",
        "duplicate_blocks": 1,
        "duplicate_entities": 2,
    }

    add_resolution_findings(
        findings,
        {
            "invalid_contracts": {"invalid_contracts": 0},
            "duplicate_identifier_blocks_top": [
                {
                    "entity_type": "authorship",
                    "namespace": "openalex_work_id",
                    "resolution_risk": "contextual_or_composite_identifier",
                    "composite_key_status": "covered_by_unique_composite_key",
                    "duplicate_blocks": 500,
                    "duplicate_entities": 10_000,
                }
            ],
            "actionable_duplicate_identifier_blocks": {
                "actionable_blocks": 1,
                "actionable_entities": 2,
                "top": [hidden_actionable_block],
            },
            "latest_runs_by_type": [],
        },
    )

    assert findings == [
        {
            "severity": "error",
            "code": "actionable_duplicate_identifier_blocks",
            "message": (
                "Duplicate identifier claims remain in contract-governed entity-unique "
                "or unresolved composite-key paths."
            ),
            "actionable_blocks": 1,
            "actionable_entities": 2,
            "details": [hidden_actionable_block],
        }
    ]


def test_resolution_audit_flags_incompletely_covered_composite_blocks() -> None:
    findings: list[dict[str, Any]] = []
    actionable_block = {
        "entity_type": "clinical_trial_site",
        "namespace": "nct_id",
        "resolution_risk": "contextual_or_composite_identifier",
        "composite_key_status": "composite_key_incomplete_coverage",
        "duplicate_blocks": 3,
        "duplicate_entities": 40,
    }

    add_resolution_findings(
        findings,
        {
            "invalid_contracts": {"invalid_contracts": 0},
            "actionable_duplicate_identifier_blocks": {
                "actionable_blocks": 3,
                "actionable_entities": 40,
                "top": [actionable_block],
            },
            "latest_runs_by_type": [],
        },
    )

    assert findings == [
        {
            "severity": "error",
            "code": "actionable_duplicate_identifier_blocks",
            "message": (
                "Duplicate identifier claims remain in contract-governed entity-unique "
                "or unresolved composite-key paths."
            ),
            "actionable_blocks": 3,
            "actionable_entities": 40,
            "details": [actionable_block],
        }
    ]


def test_resolution_audit_reports_protected_source_conflicts_as_info() -> None:
    findings: list[dict[str, Any]] = []
    conflict_block = {
        "entity_type": "author",
        "namespace": "openalex_author_id",
        "resolution_risk": "cannot_link_conflict_block",
        "duplicate_blocks": 1,
        "duplicate_entities": 3,
        "cannot_link_conflict_samples": [
            {
                "normalized_value": "A5011161870",
                "claim_sample_limit": 3,
            }
        ],
    }

    add_resolution_findings(
        findings,
        {
            "invalid_contracts": {"invalid_contracts": 0},
            "duplicate_identifier_blocks_top": [conflict_block],
            "source_data_conflicts": {
                "cannot_link_conflict_blocks": 1,
                "cannot_link_conflict_entities": 3,
                "cannot_link_conflict_pairs": 3,
                "claim_review_actions": 0,
                "top": [conflict_block],
            },
            "latest_runs_by_type": [],
        },
    )

    assert findings == [
        {
            "severity": "info",
            "code": "protected_source_data_identifier_conflicts",
            "message": (
                "Trusted source claims disagree, and the affected identifier "
                "duplicate blocks are protected by cannot-link decisions."
            ),
            "cannot_link_conflict_blocks": 1,
            "cannot_link_conflict_entities": 3,
            "cannot_link_conflict_pairs": 3,
            "claim_review_actions": 0,
            "samples": [
                {
                    "entity_type": "author",
                    "namespace": "openalex_author_id",
                    "normalized_value": "A5011161870",
                    "duplicate_blocks": 1,
                    "duplicate_entities": 3,
                    "cannot_link_pairs": 0,
                    "protected_cannot_link_decisions": 0,
                    "conflict_sample_count": 1,
                    "claim_review_actions": [],
                    "protected_decision_samples": [],
                    "conflicting_identifier_namespaces": [],
                }
            ],
        }
    ]
