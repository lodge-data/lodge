from __future__ import annotations

import backend.modules.ontology.identity_resolution.auditing.accuracy_audit as audit
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.auditing.accuracy_audit import (
    _entity_type_audit,
    identity_accuracy_runtime_summary,
)


def test_identity_accuracy_runtime_summary_ranks_bounded_stages() -> None:
    summary = identity_accuracy_runtime_summary(
        {
            "active_entity_types": 0.25,
            "author.active_contract": 0.05,
            "author.entity_type_audit": 4.5,
            "institution.entity_type_audit": 1.0,
            "summary_and_findings": 0.25,
            "organization.entity_type_audit": 0.5,
        }
    )

    assert summary == {
        "stage_count": 6,
        "total_stage_seconds": 6.55,
        "slowest_stage": "author.entity_type_audit",
        "slowest_stage_seconds": 4.5,
        "slowest_stages": [
            {
                "stage": "author.entity_type_audit",
                "seconds": 4.5,
                "share": 0.687023,
            },
            {
                "stage": "institution.entity_type_audit",
                "seconds": 1.0,
                "share": 0.152672,
            },
            {
                "stage": "organization.entity_type_audit",
                "seconds": 0.5,
                "share": 0.076336,
            },
            {
                "stage": "active_entity_types",
                "seconds": 0.25,
                "share": 0.038168,
            },
            {
                "stage": "summary_and_findings",
                "seconds": 0.25,
                "share": 0.038168,
            },
        ],
    }


def test_identity_accuracy_runtime_summary_handles_empty_timings() -> None:
    assert identity_accuracy_runtime_summary({}) == {
        "stage_count": 0,
        "total_stage_seconds": 0,
        "slowest_stage": None,
        "slowest_stage_seconds": 0.0,
        "slowest_stages": [],
    }


def test_entity_type_audit_uses_non_overlapping_base_payload_timing(
    monkeypatch,
) -> None:
    project = Project(name="Runtime timing test")
    monkeypatch.setattr(
        audit,
        "latest_run_payload",
        lambda *_args, **_kwargs: {"status": "none"},
    )
    monkeypatch.setattr(
        audit,
        "identifier_claim_quality_by_namespace",
        lambda *_args, **_kwargs: {
            "coverage": {},
            "duplicate_identifier_blocks": {},
            "conflicting_claim_entities": {},
        },
    )
    monkeypatch.setattr(audit, "source_mapping_payloads", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(
        audit,
        "source_projection_type_mismatches",
        lambda *_args, **_kwargs: {},
    )
    monkeypatch.setattr(
        audit,
        "relationship_identifier_coverage",
        lambda *_args, **_kwargs: {},
    )
    monkeypatch.setattr(
        audit,
        "missing_entity_unique_claim_breakdown",
        lambda *_args, **_kwargs: {"document_entities": 1},
    )
    monkeypatch.setattr(audit, "decision_quality_by_entity_type", lambda *_a, **_k: {})
    monkeypatch.setattr(audit, "why_not_merged", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(
        audit,
        "document_context_identifier_claim_diagnostics_for_project",
        lambda *_args, **_kwargs: {"specs": 0, "by_entity_type": []},
    )
    monkeypatch.setattr(
        audit,
        "document_authority_enrichment_needs_for_project",
        lambda *_args, **_kwargs: {"total_missing_document_entities": 1},
    )
    monkeypatch.setattr(
        audit.claim_samples,
        "missing_entity_unique_claim_samples_for_reasons",
        lambda *_args, **_kwargs: [],
    )

    row = _entity_type_audit(
        object(),
        project=project,
        tenant_id=None,
        entity_type="author",
        entity_count=1,
        contract=None,
        sample_size=1,
    )

    timings = row["stage_timings_sec"]
    assert "base_payload_assembly" in timings
    assert "metric_payload" not in timings
    assert row["runtime"]["slowest_stages"]
    assert row["runtime"]["stage_count"] == len(timings)
    assert row["document_authority_enrichment"]["source_context_gaps"][
        "no_source_context_spec_entities"
    ] == 1
    assert row["active_entities"] == 1
