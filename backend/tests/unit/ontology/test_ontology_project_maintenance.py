"""Tests for project-scale ontology maintenance orchestration."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

from pytest import MonkeyPatch
from sqlmodel import Session

import backend.modules.ontology.project_ontology.maintenance as project_maintenance
from backend.models.projects.projects import Project
from backend.modules.ontology.project_ontology.maintenance import run_project_ontology_maintenance


def test_maintenance_dry_run_plans_repair_steps_without_mutating(
    db_session: Session,
    project: Project,
    monkeypatch: MonkeyPatch,
) -> None:
    calls: list[str] = []
    source_health = {
        "active_mappings_scanned": 2,
        "readable_mappings": 0,
        "degraded_mappings": 0,
        "unreadable_mappings": 2,
        "unknown_mappings": 0,
        "details": [{"mapping_id": "missing-source"}],
    }

    monkeypatch.setattr(
        project_maintenance,
        "project_active_mapping_source_health",
        lambda *_args, **_kwargs: source_health,
    )
    monkeypatch.setattr(
        project_maintenance,
        "project_active_mapping_materialization_freshness",
        lambda *_args, **_kwargs: {
            "active_mappings_scanned": 2,
            "fresh_mappings": 1,
            "stale_mappings": 1,
            "never_run_mappings": 0,
            "not_terminal_mappings": 0,
            "row_error_mappings": 0,
        },
    )
    monkeypatch.setattr(
        project_maintenance,
        "plan_project_tabular_materialization_refresh",
        lambda *_args, **_kwargs: {
            "refreshable_mappings": 1,
            "target_mapping_ids": ["11111111-1111-4111-8111-111111111111"],
        },
    )
    monkeypatch.setattr(
        project_maintenance,
        "recover_project_tabular_sources",
        lambda *_args, **_kwargs: {
            "active_problem_sources_scanned": 2,
            "recoverable_mappings": 1,
            "recovered_mappings": 0,
            "recoverable_rows": 10,
        },
    )

    def fail_if_called(*_args: Any, **_kwargs: Any) -> None:
        calls.append("mutating_call")
        raise AssertionError("dry run called a mutating maintenance function")

    monkeypatch.setattr(
        project_maintenance,
        "deactivate_unreadable_active_mappings",
        fail_if_called,
    )
    monkeypatch.setattr(
        project_maintenance,
        "refresh_stale_tabular_materializations",
        fail_if_called,
    )
    monkeypatch.setattr(
        project_maintenance,
        "materialize_committed_network_graph_projection",
        fail_if_called,
    )
    monkeypatch.setattr(
        project_maintenance,
        "_network_projection_status",
        lambda *_args, **_kwargs: {"status": "missing", "current_signature": "sig"},
    )

    result = run_project_ontology_maintenance(
        db_session,
        project=project,
        actor_id=None,
        apply=False,
        quarantine_unrecoverable=True,
    )

    assert calls == []
    assert result["recovery"]["recoverable_mappings"] == 1
    assert result["deactivation"]["status"] == "planned"
    assert result["materialization_refresh"]["status"] == "planned"
    assert result["network_projection"]["status"] == "planned"
    assert result["status"] == "needs_attention"


def test_maintenance_apply_runs_canonical_sequence(
    db_session: Session,
    project: Project,
    monkeypatch: MonkeyPatch,
) -> None:
    calls: list[str] = []
    source_health_payloads = iter(
        [
            _source_health(unreadable=2),
            _source_health(unreadable=1),
            _source_health(unreadable=0),
            _source_health(unreadable=0),
        ]
    )
    freshness_payloads = iter(
        [
            _freshness(stale=1),
            _freshness(stale=0),
        ]
    )

    monkeypatch.setattr(
        project_maintenance,
        "project_active_mapping_source_health",
        lambda *_args, **_kwargs: next(source_health_payloads),
    )
    monkeypatch.setattr(
        project_maintenance,
        "project_active_mapping_materialization_freshness",
        lambda *_args, **_kwargs: next(freshness_payloads),
    )
    monkeypatch.setattr(
        project_maintenance,
        "plan_project_tabular_materialization_refresh",
        lambda *_args, **_kwargs: {"refreshable_mappings": 1, "target_mapping_ids": ["m1"]},
    )

    def recover(*_args: Any, **kwargs: Any) -> dict[str, Any]:
        calls.append(f"recover:{kwargs['apply']}")
        return {"recovered_mappings": 1, "recoverable_mappings": 1}

    def deactivate(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        calls.append("deactivate")
        return {"deactivated_mappings": 1}

    def refresh(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        calls.append("refresh")
        return {"queued_mappings": 1, "refreshed_mappings": 0, "failures": []}

    projection = _projection(project, signature="fresh-sig")

    def materialize(*_args: Any, **_kwargs: Any) -> Any:
        calls.append("projection")
        return projection

    monkeypatch.setattr(project_maintenance, "recover_project_tabular_sources", recover)
    monkeypatch.setattr(project_maintenance, "deactivate_unreadable_active_mappings", deactivate)
    monkeypatch.setattr(project_maintenance, "refresh_stale_tabular_materializations", refresh)
    monkeypatch.setattr(
        project_maintenance,
        "materialize_committed_network_graph_projection",
        materialize,
    )
    monkeypatch.setattr(
        project_maintenance,
        "network_graph_signature",
        lambda *_args, **_kwargs: "fresh-sig",
    )
    monkeypatch.setattr(db_session, "refresh", lambda *_args, **_kwargs: None)
    projection_statuses = iter(
        [
            {"status": "stale", "current_signature": "old-sig"},
            {
                "status": "fresh",
                "current_signature": "fresh-sig",
                "node_count": 12,
                "edge_count": 10,
            },
        ]
    )
    monkeypatch.setattr(
        project_maintenance,
        "_network_projection_status",
        lambda *_args, **_kwargs: next(projection_statuses),
    )

    result = run_project_ontology_maintenance(
        db_session,
        project=project,
        actor_id=None,
        apply=True,
        quarantine_unrecoverable=True,
    )

    assert calls == ["recover:True", "deactivate", "refresh"]
    assert result["status"] == "clean"
    assert result["network_projection"]["status"] == "deferred"


def test_maintenance_recomputes_projection_when_recovery_changes_graph_state(
    db_session: Session,
    project: Project,
    monkeypatch: MonkeyPatch,
) -> None:
    calls: list[str] = []
    source_health_payloads = iter(
        [
            _source_health(unreadable=1),
            _source_health(unreadable=0),
            _source_health(unreadable=0),
            _source_health(unreadable=0),
        ]
    )
    freshness_payloads = iter([_freshness(), _freshness()])

    monkeypatch.setattr(
        project_maintenance,
        "project_active_mapping_source_health",
        lambda *_args, **_kwargs: next(source_health_payloads),
    )
    monkeypatch.setattr(
        project_maintenance,
        "project_active_mapping_materialization_freshness",
        lambda *_args, **_kwargs: next(freshness_payloads),
    )
    monkeypatch.setattr(
        project_maintenance,
        "plan_project_tabular_materialization_refresh",
        lambda *_args, **_kwargs: {"refreshable_mappings": 0, "target_mapping_ids": []},
    )

    def recover(*_args: Any, **kwargs: Any) -> dict[str, Any]:
        calls.append(f"recover:{kwargs['apply']}")
        return {"recovered_mappings": 1, "recoverable_mappings": 1}

    projection = _projection(project, signature="fresh-sig")

    def materialize(*_args: Any, **_kwargs: Any) -> Any:
        calls.append("projection")
        return projection

    monkeypatch.setattr(project_maintenance, "recover_project_tabular_sources", recover)
    monkeypatch.setattr(
        project_maintenance,
        "materialize_committed_network_graph_projection",
        materialize,
    )
    monkeypatch.setattr(
        project_maintenance,
        "network_graph_signature",
        lambda *_args, **_kwargs: "fresh-sig",
    )
    projection_statuses = iter(
        [
            {
                "status": "fresh",
                "current_signature": "fresh-sig",
                "node_count": 12,
                "edge_count": 10,
            },
            {
                "status": "fresh",
                "current_signature": "fresh-sig",
                "node_count": 12,
                "edge_count": 10,
            },
        ]
    )
    monkeypatch.setattr(
        project_maintenance,
        "_network_projection_status",
        lambda *_args, **_kwargs: next(projection_statuses),
    )

    result = run_project_ontology_maintenance(
        db_session,
        project=project,
        actor_id=None,
        apply=True,
    )

    assert calls == ["recover:True", "projection"]
    assert result["network_projection"]["status"] == "fresh"
    assert result["network_projection"]["projection"]["node_count"] == 12
    assert result["status"] == "clean"


def test_maintenance_status_requires_projection_and_fresh_sources() -> None:
    assert (
        project_maintenance._maintenance_status(
            source_health=_source_health(degraded=1),
            materialization_freshness=_freshness(),
            network_projection={"status": "fresh"},
        )
        == "needs_attention"
    )
    assert (
        project_maintenance._maintenance_status(
            source_health=_source_health(),
            materialization_freshness=_freshness(never_run=1),
            network_projection={"status": "fresh"},
        )
        == "needs_attention"
    )
    assert (
        project_maintenance._maintenance_status(
            source_health=_source_health(),
            materialization_freshness=_freshness(),
            network_projection={"status": "fresh"},
        )
        == "clean"
    )


def _source_health(
    *,
    unreadable: int = 0,
    degraded: int = 0,
    unknown: int = 0,
) -> dict[str, Any]:
    return {
        "readable_mappings": 1,
        "degraded_mappings": degraded,
        "unreadable_mappings": unreadable,
        "unknown_mappings": unknown,
        "details": [],
    }


def _freshness(
    *,
    stale: int = 0,
    never_run: int = 0,
) -> dict[str, Any]:
    return {
        "fresh_mappings": 1,
        "stale_mappings": stale,
        "never_run_mappings": never_run,
        "not_terminal_mappings": 0,
        "row_error_mappings": 0,
    }


def _projection(project: Project, *, signature: str) -> SimpleNamespace:
    return SimpleNamespace(
        id=project.id,
        graph_signature=signature,
        layout_algorithm=project_maintenance.NETWORK_GRAPH_LAYOUT_ALGORITHM,
        node_count=12,
        edge_count=10,
        community_count=2,
        metadata_json={},
        updated_at=datetime.now(timezone.utc),
    )
