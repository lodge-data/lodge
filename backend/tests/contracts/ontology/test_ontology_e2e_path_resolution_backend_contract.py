"""Resolution backend coverage for the ontology path audit."""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    EntityGraphRevision,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit import collect_ontology_e2e_path_audit
from backend.modules.ontology.identity_resolution.contracts import (
    default_activation_gate_config_for_strategy,
)


def test_e2e_path_audit_warns_on_probabilistic_scoring_fallback(
    db_session: Session,
    project: Project,
) -> None:
    _active_revision(db_session, project, membership_count=2)
    contract = _contract(
        db_session,
        project,
        entity_type="organization",
        strategy="probabilistic_auto",
    )
    db_session.add(
        EntityResolutionRun(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            project_id=project.id,
            contract_id=contract.id,
            contract_version=contract.version,
            entity_type_name="organization",
            status="completed",
            engine="sql_blocked_heuristic",
            counts={"review": 0, "candidate_pairs_considered": 2},
            metadata_json={
                "scoring_backend": "sql_blocked_heuristic",
                "splink_installed": False,
                "activation_gate": {"status": "pass", "blocked": False},
                "candidate_summary": {
                    "probabilistic": {
                        "scoring_backend": "sql_blocked_heuristic",
                        "splink_installed": False,
                    }
                },
            },
        )
    )
    db_session.commit()

    payload = collect_ontology_e2e_path_audit(
        db_session,
        project_id=project.id,
        read_only=False,
    )

    warnings = {
        finding["code"]: finding
        for finding in payload["findings"]
        if finding["severity"] == "warning"
    }
    assert warnings["resolution_probabilistic_scoring_fallback"] == {
        "severity": "warning",
        "code": "resolution_probabilistic_scoring_fallback",
        "message": (
            "Latest probabilistic entity-resolution run used a fallback "
            "scoring backend instead of a scalable probabilistic backend."
        ),
        "entity_type": "organization",
        "scoring_backend": "sql_blocked_heuristic",
        # Sorted membership of SCALABLE_PROBABILISTIC_SCORING_BACKENDS. The binary
        # Fellegi-Sunter lane joined it: a run that decided pairs there did real
        # adjudication, so it must not read as the heuristic fallback this gate
        # exists to catch.
        "accepted_backends": [
            "learned_cross_encoder",
            "llm_judge",
            "probabilistic_fs",
        ],
    }


def test_e2e_path_audit_accepts_llm_judge_backend(
    db_session: Session,
    project: Project,
) -> None:
    # llm_judge is a scalable categorical adjudicator, so a probabilistic run that
    # scored with it does not raise the fallback-backend warning.
    _active_revision(db_session, project, membership_count=2)
    contract = _contract(
        db_session,
        project,
        entity_type="organization",
        strategy="probabilistic_auto",
    )
    db_session.add(
        EntityResolutionRun(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            project_id=project.id,
            contract_id=contract.id,
            contract_version=contract.version,
            entity_type_name="organization",
            status="completed",
            engine="llm_judge",
            counts={"review": 0, "candidate_pairs_considered": 2},
            metadata_json={
                "scoring_backend": "llm_judge",
                "activation_gate": {"status": "pass", "blocked": False},
                "candidate_summary": {
                    "probabilistic": {
                        "scoring_backend": "llm_judge",
                    }
                },
            },
        )
    )
    db_session.commit()

    payload = collect_ontology_e2e_path_audit(
        db_session,
        project_id=project.id,
        read_only=False,
    )

    assert "resolution_probabilistic_scoring_fallback" not in {
        finding["code"] for finding in payload["findings"]
    }


def test_e2e_path_audit_fails_on_active_probabilistic_run_without_activation_gate(
    db_session: Session,
    project: Project,
) -> None:
    _active_revision(db_session, project, membership_count=2)
    contract = _contract(
        db_session,
        project,
        entity_type="organization",
        strategy="probabilistic_auto",
    )
    db_session.add(
        EntityResolutionRun(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            project_id=project.id,
            contract_id=contract.id,
            contract_version=contract.version,
            entity_type_name="organization",
            status="completed",
            engine="sql_blocked_calibrated",
            counts={
                "review": 0,
                "candidate_pairs_considered": 12,
                "candidates_generated": 4,
                "auto_merge": 2,
                "decisions_written": 2,
                "graph_changing_decisions": 2,
            },
            metadata_json={
                "scoring_backend": "sql_blocked_calibrated",
                "activation_gate": {
                    "status": "not_configured",
                    "blocked": False,
                    "config": {},
                },
                "candidate_summary": {
                    "probabilistic": {
                        "candidate_pairs": 12,
                        "scoring_backend": "sql_blocked_calibrated",
                    }
                },
            },
        )
    )
    db_session.commit()

    payload = collect_ontology_e2e_path_audit(
        db_session,
        project_id=project.id,
        read_only=False,
    )

    errors = {
        finding["code"]: finding
        for finding in payload["findings"]
        if finding["severity"] == "error"
    }
    assert payload["gate_status"] == "fail"
    assert errors["resolution_probabilistic_activation_gate_missing"] == {
        "severity": "error",
        "code": "resolution_probabilistic_activation_gate_missing",
        "message": (
            "Latest probabilistic entity-resolution run considered candidates "
            "or wrote decisions without a configured activation gate."
        ),
        "entity_type": "organization",
        "activity_counts": {
            "candidate_pairs_considered": 12,
            "candidates_generated": 4,
            "decisions_written": 2,
            "auto_merge": 2,
            "review": 0,
            "cannot_link": 0,
            "review_total": 0,
            "graph_changing_decisions": 2,
        },
    }


def test_e2e_path_audit_allows_zero_activity_probabilistic_run_without_activation_gate(
    db_session: Session,
    project: Project,
) -> None:
    _active_revision(db_session, project, membership_count=2)
    contract = _contract(
        db_session,
        project,
        entity_type="organization",
        strategy="probabilistic_auto",
    )
    db_session.add(
        EntityResolutionRun(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            project_id=project.id,
            contract_id=contract.id,
            contract_version=contract.version,
            entity_type_name="organization",
            status="completed",
            engine="sql_blocked_calibrated",
            counts={
                "entities_scanned": 3,
                "review": 0,
                "candidate_pairs_considered": 0,
                "candidates_generated": 0,
                "auto_merge": 0,
                "decisions_written": 0,
                "graph_changing_decisions": 0,
            },
            metadata_json={
                "scoring_backend": "sql_blocked_calibrated",
                "activation_gate": {
                    "status": "not_configured",
                    "blocked": False,
                    "config": {},
                },
                "candidate_summary": {
                    "probabilistic": {
                        "candidate_pairs": 0,
                        "scoring_backend": "sql_blocked_calibrated",
                    }
                },
            },
        )
    )
    db_session.commit()

    payload = collect_ontology_e2e_path_audit(
        db_session,
        project_id=project.id,
        read_only=False,
    )

    assert "resolution_probabilistic_activation_gate_missing" not in {
        finding["code"] for finding in payload["findings"]
    }


def test_e2e_path_audit_fails_on_any_resolution_candidate_truncation(
    db_session: Session,
    project: Project,
) -> None:
    _active_revision(db_session, project, membership_count=2)
    contract = _contract(
        db_session,
        project,
        entity_type="publication",
        strategy="probabilistic_auto",
    )
    db_session.add(
        EntityResolutionRun(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            project_id=project.id,
            contract_id=contract.id,
            contract_version=contract.version,
            entity_type_name="publication",
            status="completed",
            engine="splink_duckdb",
            counts={"review": 0, "candidate_pairs_considered": 2000},
            metadata_json={
                "scoring_backend": "splink_duckdb",
                "activation_gate": {"status": "pass", "blocked": False},
                "candidate_summary": {
                    "hard_identifier": {
                        "candidate_pairs": 500,
                        "candidate_pairs_truncated": True,
                    },
                    "composite_key": {
                        "candidate_pairs": 600,
                        "candidate_pairs_truncated": True,
                        "max_candidate_pairs": 500,
                    },
                    "probabilistic": {
                        "candidate_pairs": 900,
                        "candidate_pairs_truncated": True,
                        "max_candidate_pairs": 750,
                        "scoring_backend": "splink_duckdb",
                    },
                },
            },
        )
    )
    db_session.commit()

    payload = collect_ontology_e2e_path_audit(
        db_session,
        project_id=project.id,
        read_only=False,
    )

    errors = {
        finding["code"]: finding
        for finding in payload["findings"]
        if finding["severity"] == "error"
    }
    assert payload["gate_status"] == "fail"
    assert errors["resolution_candidate_pairs_truncated"] == {
        "severity": "error",
        "code": "resolution_candidate_pairs_truncated",
        "message": "Latest resolution run truncated candidate pairs.",
        "entity_type": "publication",
        "sources": [
            {"source": "hard_identifier", "candidate_pairs": 500},
            {
                "source": "composite_key",
                "candidate_pairs": 600,
                "max_candidate_pairs": 500,
            },
            {
                "source": "probabilistic",
                "candidate_pairs": 900,
                "max_candidate_pairs": 750,
            },
        ],
        "candidate_pairs": 2000,
    }


def test_e2e_path_audit_fails_when_active_type_has_no_resolution_run(
    db_session: Session,
    project: Project,
) -> None:
    _active_revision(db_session, project, membership_count=1)
    contract = _contract(
        db_session,
        project,
        entity_type="clinical_condition",
        strategy="deterministic_only",
    )
    db_session.add(
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="clinical_condition",
            canonical_name="Obesity",
            aliases=[],
            properties={},
            mention_count=1,
        )
    )
    db_session.commit()

    payload = collect_ontology_e2e_path_audit(
        db_session,
        project_id=project.id,
        read_only=False,
    )

    errors = {
        finding["code"]: finding
        for finding in payload["findings"]
        if finding["severity"] == "error"
    }
    assert payload["resolution"]["active_entity_types_without_latest_run"] == [
        {
            "entity_type_name": "clinical_condition",
            "active_entities": 1,
            "contract_strategy": "deterministic_only",
            "contract_id": str(contract.id),
        }
    ]
    assert errors["resolution_latest_run_missing_for_active_entity_types"] == {
        "severity": "error",
        "code": "resolution_latest_run_missing_for_active_entity_types",
        "message": (
            "Active non-disabled entity types have no completed or attempted "
            "contract-backed resolution run."
        ),
        "details": payload["resolution"]["active_entity_types_without_latest_run"],
    }


def _active_revision(
    session: Session,
    project: Project,
    *,
    membership_count: int,
) -> EntityGraphRevision:
    revision = EntityGraphRevision(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status="active",
        source_kind="test",
        metadata_json={"membership_count": membership_count},
    )
    project.active_entity_graph_revision_id = revision.id
    session.add(project)
    session.add(revision)
    session.flush()
    return revision


def _contract(
    session: Session,
    project: Project,
    *,
    entity_type: str,
    strategy: str,
) -> EntityResolutionContract:
    contract = EntityResolutionContract(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=entity_type,
        strategy=strategy,
        activation_gate_config=default_activation_gate_config_for_strategy(strategy),
    )
    session.add(contract)
    session.flush()
    return contract
