"""Scheduled tick that wakes operational rules.

Four sweeps in one task, because they share a per-project pass and a rule
author does not think of them as separate machinery: events since the
watermark, objects that have dwelt past a threshold, schedules whose bucket is
due, and geofence occupancy.

The zone sweep is last on purpose. It is the only one that reconciles state
before it fires -- it re-derives who is inside every fence -- so running it
after the cheap passes keeps a project with no fences paying almost nothing,
and a fence sweep that fails cannot cost the other three their tick.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlmodel import Session, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.projects.projects import Project
from backend.modules.ontology.rules.dispatch import (
    dispatch_events_for_project,
    sweep_dwell_rules_for_project,
    sweep_scheduled_rules_for_project,
)
from backend.modules.ontology.rules.zones import sweep_zone_rules_for_project

logger = logging.getLogger(__name__)


def run_scheduled_operational_rules(session: Session) -> None:
    """Sweep every project once."""
    totals = {"projects": 0, "fired": 0, "skipped": 0, "missed_buckets": 0, "zone_stale": 0}
    # Tenant comes along because the geofence sweep reads placements, and
    # ``entity_geo_positions`` is keyed on (project, tenant): legacy projects
    # mix NULL-tenant and tenanted rows, and probing under the wrong one finds
    # nothing while reporting a clean pass.
    projects = list(session.exec(select(Project.id, Project.tenant_id)).all())
    # Explicitly Main-scoped. Branch scope is ambient, and the admin run-now
    # route enqueues with whatever branch the caller had selected, so without
    # this a manual trigger would sweep every project under one project's
    # branch.
    with selected_branch_scope(None):
        for project_id, tenant_id in projects:
            try:
                counts = _sweep_project(session, project_id, tenant_id)
                session.commit()
            except Exception:
                # One project's bad rule must not stop every other project's
                # lifecycle. The failure is logged and the next tick retries it;
                # the occurrence keys make that retry safe.
                session.rollback()
                logger.exception(
                    "operational rule sweep failed for project %s", project_id
                )
                continue
            totals["projects"] += 1
            for key in ("fired", "skipped", "missed_buckets", "zone_stale"):
                totals[key] += counts.get(key, 0)
    if totals["fired"] or totals["missed_buckets"] or totals["zone_stale"]:
        logger.info(
            "Operational rules: projects=%d fired=%d skipped=%d missed_buckets=%d "
            "zone_stale=%d",
            totals["projects"],
            totals["fired"],
            totals["skipped"],
            totals["missed_buckets"],
            totals["zone_stale"],
        )
    if totals["zone_stale"]:
        # A fence over the candidate cap or with an unreadable boundary is
        # reconciling nothing. Logged as a warning rather than folded into the
        # info line: its occupancies are frozen, so its rules are silently
        # not firing, and that looks identical to a quiet yard.
        logger.warning(
            "Operational rules: %d geofence(s) could not be reconciled this tick",
            totals["zone_stale"],
        )


def _sweep_project(session: Session, project_id: Any, tenant_id: Any) -> dict[str, int]:
    counts: dict[str, int] = {
        "fired": 0,
        "skipped": 0,
        "missed_buckets": 0,
        "zone_stale": 0,
    }
    for result in (
        dispatch_events_for_project(session, project_id=project_id),
        sweep_dwell_rules_for_project(session, project_id=project_id),
        sweep_scheduled_rules_for_project(session, project_id=project_id),
        sweep_zone_rules_for_project(
            session, project_id=project_id, tenant_id=tenant_id
        ),
    ):
        for key in counts:
            counts[key] += result.get(key, 0)
    return counts


__all__ = ["run_scheduled_operational_rules"]
