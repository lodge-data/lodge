"""Project-scale ontology maintenance orchestration."""

from __future__ import annotations

import time
import uuid
from typing import Any

from sqlmodel import Session

from backend.core.middleware.tenant_context import set_current_tenant_id
from backend.core.network.projections.contracts import NETWORK_GRAPH_LAYOUT_ALGORITHM
from backend.core.network.projections.materialization import (
    materialize_committed_network_graph_projection,
)
from backend.core.network.projections.signature import network_graph_signature
from backend.core.network.projections.store import load_network_graph_projection
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.ontology.tabular_mapping.materialization.freshness import (
    plan_project_tabular_materialization_refresh,
    project_active_mapping_materialization_freshness,
    refresh_stale_tabular_materializations,
)
from backend.modules.ontology.tabular_mapping.sources.health import (
    deactivate_unreadable_active_mappings,
    project_active_mapping_source_health,
)
from backend.modules.ontology.tabular_mapping.sources.recovery import (
    recover_project_tabular_sources,
)


def run_project_ontology_maintenance(
    session: Session,
    *,
    project: Project,
    actor_id: uuid.UUID | None,
    apply: bool,
    recover_sources: bool = True,
    quarantine_unrecoverable: bool = False,
    refresh_materializations: bool = True,
    recompute_network_projection: bool = True,
    force_network_projection: bool = False,
    max_details: int = 100,
    max_refresh_mappings: int | None = None,
) -> dict[str, Any]:
    """Run the canonical ontology source repair and projection maintenance path."""

    set_current_tenant_id(project.tenant_id)
    started = time.perf_counter()
    before_source_health = project_active_mapping_source_health(
        session,
        project=project,
        max_details=max_details,
    )
    before_freshness = project_active_mapping_materialization_freshness(
        session,
        project=project,
        max_details=max_details,
    )
    before_projection = _network_projection_status(session, project=project)

    recovery = _maybe_recover_sources(
        session,
        project=project,
        actor_id=actor_id,
        apply=apply,
        enabled=recover_sources,
        max_details=max_details,
    )
    if apply and int((recovery or {}).get("recovered_mappings") or 0):
        session.commit()

    after_recovery_source_health = project_active_mapping_source_health(
        session,
        project=project,
        max_details=max_details,
    )
    deactivation = _maybe_quarantine_unrecoverable(
        session,
        project=project,
        actor_id=actor_id,
        apply=apply,
        enabled=quarantine_unrecoverable,
        source_health=after_recovery_source_health,
        max_details=max_details,
    )

    refresh_plan = plan_project_tabular_materialization_refresh(
        session,
        project=project,
        max_details=max_details,
        max_mappings=max_refresh_mappings,
    )
    refresh = _maybe_refresh_materializations(
        session,
        project=project,
        actor_id=actor_id,
        apply=apply,
        enabled=refresh_materializations,
        max_details=max_details,
        max_mappings=max_refresh_mappings,
        plan=refresh_plan,
    )

    after_refresh_source_health = project_active_mapping_source_health(
        session,
        project=project,
        max_details=max_details,
    )
    after_refresh_freshness = project_active_mapping_materialization_freshness(
        session,
        project=project,
        max_details=max_details,
    )
    projection = _maybe_recompute_network_projection(
        session,
        project=project,
        apply=apply,
        enabled=recompute_network_projection,
        force=force_network_projection,
        before_projection=before_projection,
        recovery=recovery,
        deactivation=deactivation,
        refresh=refresh,
    )
    final_projection = _network_projection_status(session, project=project)

    if not apply:
        session.rollback()

    return {
        "project": _project_payload(project),
        "options": {
            "apply": apply,
            "recover_sources": recover_sources,
            "quarantine_unrecoverable": quarantine_unrecoverable,
            "refresh_materializations": refresh_materializations,
            "recompute_network_projection": recompute_network_projection,
            "force_network_projection": force_network_projection,
            "max_details": max_details,
            "max_refresh_mappings": max_refresh_mappings,
        },
        "before": {
            "source_health": before_source_health,
            "materialization_freshness": before_freshness,
            "network_projection": before_projection,
        },
        "recovery": recovery,
        "source_health_after_recovery": after_recovery_source_health,
        "deactivation": deactivation,
        "materialization_refresh_plan": refresh_plan,
        "materialization_refresh": refresh,
        "after": {
            "source_health": after_refresh_source_health,
            "materialization_freshness": after_refresh_freshness,
            "network_projection": final_projection,
        },
        "network_projection": projection,
        "status": _maintenance_status(
            source_health=after_refresh_source_health,
            materialization_freshness=after_refresh_freshness,
            network_projection=final_projection,
        ),
        "duration_sec": round(time.perf_counter() - started, 3),
    }


def _maybe_recover_sources(
    session: Session,
    *,
    project: Project,
    actor_id: uuid.UUID | None,
    apply: bool,
    enabled: bool,
    max_details: int,
) -> dict[str, Any]:
    if not enabled:
        return {"enabled": False, "reason": "source recovery disabled"}
    recovery = recover_project_tabular_sources(
        session,
        project=project,
        actor_id=actor_id,
        apply=apply,
        max_details=max_details,
    )
    recovery["enabled"] = True
    return recovery


def _maybe_quarantine_unrecoverable(
    session: Session,
    *,
    project: Project,
    actor_id: uuid.UUID | None,
    apply: bool,
    enabled: bool,
    source_health: dict[str, Any],
    max_details: int,
) -> dict[str, Any]:
    unreadable = int(source_health.get("unreadable_mappings") or 0)
    if not enabled:
        return {
            "enabled": False,
            "reason": "unrecoverable source quarantine disabled",
            "remaining_unreadable_mappings": unreadable,
        }
    if unreadable <= 0:
        return {
            "enabled": True,
            "status": "skipped",
            "reason": "no unreadable mappings remain after recovery",
            "remaining_unreadable_mappings": 0,
        }
    if not apply:
        return {
            "enabled": True,
            "status": "planned",
            "remaining_unreadable_mappings": unreadable,
            "details": source_health.get("details") or [],
        }
    deactivation = deactivate_unreadable_active_mappings(
        session,
        project=project,
        actor_id=actor_id,
        max_details=max_details,
    )
    session.commit()
    deactivation["enabled"] = True
    return deactivation


def _maybe_refresh_materializations(
    session: Session,
    *,
    project: Project,
    actor_id: uuid.UUID | None,
    apply: bool,
    enabled: bool,
    max_details: int,
    max_mappings: int | None,
    plan: dict[str, Any],
) -> dict[str, Any]:
    if not enabled:
        return {"enabled": False, "reason": "materialization refresh disabled"}
    if int(plan.get("refreshable_mappings") or 0) <= 0:
        return {"enabled": True, "status": "skipped", "reason": "no stale mappings", "plan": plan}
    if not apply:
        return {"enabled": True, "status": "planned", "plan": plan}
    refresh = refresh_stale_tabular_materializations(
        session,
        project=project,
        actor_id=actor_id,
        max_details=max_details,
        max_mappings=max_mappings,
    )
    refresh["enabled"] = True
    return refresh


def _maybe_recompute_network_projection(
    session: Session,
    *,
    project: Project,
    apply: bool,
    enabled: bool,
    force: bool,
    before_projection: dict[str, Any],
    recovery: dict[str, Any],
    deactivation: dict[str, Any],
    refresh: dict[str, Any],
) -> dict[str, Any]:
    if not enabled:
        return {"enabled": False, "reason": "network projection recompute disabled"}
    if apply and int(refresh.get("queued_mappings") or 0) > 0 and not force:
        return {
            "enabled": True,
            "status": "deferred",
            "reason": "materializations are queued; projection refresh follows their completion",
        }
    should_recompute = force or before_projection.get("status") != "fresh" or _changed_graph(
        recovery=recovery,
        deactivation=deactivation,
        refresh=refresh,
    )
    if not should_recompute:
        return {"enabled": True, "status": "skipped", "reason": "projection already fresh"}
    if not apply:
        return {
            "enabled": True,
            "status": "planned",
            "reason": "projection is missing/stale or graph maintenance would invalidate it",
            "before": before_projection,
        }

    started = time.perf_counter()
    projection = materialize_committed_network_graph_projection(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    current_signature = network_graph_signature(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    return {
        "enabled": True,
        "status": _projection_status(
            projection,
            current_signature=current_signature,
        ),
        "duration_sec": round(time.perf_counter() - started, 3),
        "projection": _projection_payload(
            projection,
            current_signature=current_signature,
        ),
    }


def _changed_graph(
    *,
    recovery: dict[str, Any],
    deactivation: dict[str, Any],
    refresh: dict[str, Any],
) -> bool:
    return (
        int(recovery.get("recovered_mappings") or 0) > 0
        or int(deactivation.get("deactivated_mappings") or 0) > 0
        or int(refresh.get("refreshed_mappings") or 0) > 0
    )


def _network_projection_status(session: Session, *, project: Project) -> dict[str, Any]:
    current_signature = network_graph_signature(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    projection = load_network_graph_projection(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    if projection is None:
        return {"status": "missing", "current_signature": current_signature}
    payload = _projection_payload(projection, current_signature=current_signature)
    payload["status"] = _projection_status(projection, current_signature=current_signature)
    return payload


def _projection_status(
    projection: NetworkGraphProjection | None,
    *,
    current_signature: str,
) -> str:
    if projection is None:
        return "missing"
    if (
        projection.graph_signature == current_signature
        and projection.layout_algorithm == NETWORK_GRAPH_LAYOUT_ALGORITHM
    ):
        return "fresh"
    return "stale"


def _projection_payload(
    projection: NetworkGraphProjection,
    *,
    current_signature: str,
) -> dict[str, Any]:
    return {
        "id": str(projection.id),
        "status": _projection_status(projection, current_signature=current_signature),
        "current_signature": current_signature,
        "signature": projection.graph_signature,
        "layout_algorithm": projection.layout_algorithm,
        "expected_layout_algorithm": NETWORK_GRAPH_LAYOUT_ALGORITHM,
        "node_count": projection.node_count,
        "edge_count": projection.edge_count,
        "community_count": projection.community_count,
        "metadata_json": projection.metadata_json or {},
        "updated_at": projection.updated_at,
    }


def _maintenance_status(
    *,
    source_health: dict[str, Any],
    materialization_freshness: dict[str, Any],
    network_projection: dict[str, Any],
) -> str:
    if (
        source_health.get("unreadable_mappings")
        or source_health.get("unknown_mappings")
        or source_health.get("degraded_mappings")
        or materialization_freshness.get("stale_mappings")
        or materialization_freshness.get("never_run_mappings")
        or materialization_freshness.get("not_terminal_mappings")
        or materialization_freshness.get("row_error_mappings")
        or network_projection.get("status") != "fresh"
    ):
        return "needs_attention"
    return "clean"


def _project_payload(project: Project) -> dict[str, str | None]:
    return {
        "id": str(project.id),
        "tenant_id": str(project.tenant_id) if project.tenant_id else None,
        "name": project.name,
    }


__all__ = ["run_project_ontology_maintenance"]
