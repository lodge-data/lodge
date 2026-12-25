import uuid
from types import SimpleNamespace

import backend.modules.ontology.e2e_scale.harness as harness_module
from backend.modules.ontology.e2e_scale.harness import (
    OntologyE2EScaleHarnessConfig,
    run_ontology_e2e_scale_harness,
)
from backend.modules.ontology.stress_fixture import OntologyStressFixtureConfig


def test_committed_e2e_scale_harness_refreshes_audit_stats_without_vacuum(
    monkeypatch,
) -> None:
    project_id = uuid.uuid4()
    project = SimpleNamespace(
        id=project_id,
        tenant_id=None,
        owner_id=uuid.uuid4(),
        active_entity_graph_revision_id=uuid.uuid4(),
    )
    calls: list[tuple[str, object]] = []
    session = SimpleNamespace(
        get=lambda _model, _id: project,
        refresh=lambda _project: calls.append(("refresh", None)),
        commit=lambda: calls.append(("commit", None)),
        expunge_all=lambda: calls.append(("expunge_all", None)),
    )
    fixture = {
        "project": {"id": str(project_id), "tenant_id": None, "name": "scale"},
        "batch_tag": "unit-stats-refresh",
        "counts": {"entities": 60_000, "relationships": 0},
        "semantic_fact_lift": {"fact_rows": 0},
    }
    identity_audit_calls: list[dict[str, object]] = []

    monkeypatch.setattr(harness_module, "_active_counts", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(
        harness_module,
        "create_ontology_stress_fixture",
        lambda *_args, **_kwargs: fixture,
    )
    monkeypatch.setattr(harness_module, "run_resolution_plan", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(
        harness_module,
        "active_entity_graph_revision_id",
        lambda *_args, **_kwargs: project.active_entity_graph_revision_id,
    )
    monkeypatch.setattr(
        harness_module,
        "materialize_network_graph_projection",
        lambda *_args, **_kwargs: SimpleNamespace(),
    )
    monkeypatch.setattr(
        harness_module,
        "collect_projection_validation",
        lambda *_args, **_kwargs: {"fresh": True},
    )
    monkeypatch.setattr(
        harness_module,
        "fixture_scope_validation",
        lambda *_args, **_kwargs: {"enabled": True},
    )
    monkeypatch.setattr(
        harness_module,
        "collect_resolution_fidelity_validation",
        lambda *_args, **_kwargs: {"enabled": True},
    )
    monkeypatch.setattr(
        harness_module,
        "active_entity_graph_revision_id",
        lambda *_args, **_kwargs: project.active_entity_graph_revision_id,
    )
    monkeypatch.setattr(
        harness_module,
        "analyze_storage_footprint_tables",
        lambda _session, *, table_names: calls.append(("analyze", table_names)),
    )
    monkeypatch.setattr(
        harness_module,
        "vacuum_analyze_storage_footprint_tables",
        lambda *_args, **_kwargs: calls.append(("vacuum", None)),
    )
    monkeypatch.setattr(
        harness_module,
        "collect_ontology_e2e_path_audit",
        lambda *_args, **_kwargs: {"gate_status": "pass"},
    )
    monkeypatch.setattr(
        harness_module,
        "collect_identity_resolution_accuracy_audit",
        lambda *_args, **kwargs: identity_audit_calls.append(kwargs) or {"gate_status": "pass"},
    )
    monkeypatch.setattr(
        harness_module,
        "collect_semantic_scope_validation",
        lambda *_args, **_kwargs: {"enabled": False},
    )
    monkeypatch.setattr(
        harness_module,
        "collect_unstructured_scope_validation",
        lambda *_args, **_kwargs: {"enabled": False},
    )
    monkeypatch.setattr(harness_module, "storage_footprint", lambda _session: {})
    monkeypatch.setattr(
        harness_module,
        "_active_counts_by_scope",
        lambda *_args, **_kwargs: {},
    )
    monkeypatch.setattr(harness_module, "_expected_active_counts", lambda _config: {})
    monkeypatch.setattr(harness_module, "gate_failures", lambda **_kwargs: [])
    monkeypatch.setattr(
        harness_module,
        "summarize_identity_accuracy_audit",
        lambda _audit, *, limit: {"gate_status": "pass", "limit": limit},
    )
    monkeypatch.setattr(
        harness_module,
        "summarize_path_audit",
        lambda _audit, *, limit: {"gate_status": "pass", "limit": limit},
    )

    payload = run_ontology_e2e_scale_harness(
        session,  # type: ignore[arg-type]
        config=OntologyE2EScaleHarnessConfig(
            stress_fixture=OntologyStressFixtureConfig(
                project_id=project_id,
                batch_tag="unit-stats-refresh",
            ),
            commit_before_audit=True,
            audit_storage_maintenance_min_rows=50_000,
            document_claim_gap_severity="error",
        ),
    )

    assert payload["gate_status"] == "pass"
    assert identity_audit_calls[0]["document_claim_gap_severity"] == "error"
    assert ("analyze", harness_module.AUDIT_HOT_TABLES) in calls
    assert ("vacuum", None) not in calls
    assert calls.index(("commit", None)) < calls.index(("analyze", harness_module.AUDIT_HOT_TABLES))
