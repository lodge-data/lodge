"""Verify cohort source completeness in a reviewed system-worker scope."""

from __future__ import annotations

import uuid

import dramatiq
from sqlalchemy import text

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.project_branches.runtime import (
    project_branch_is_active,
    resolve_project_branch_argument,
)
from backend.modules.ontology.timeseries.cohort_queries import INCOMPLETE_COHORT_INPUTS_QUERY
from backend.modules.ontology.timeseries.summary_cache_storage import cache_client
from backend.modules.ontology.timeseries.summary_integrity import (
    _TTL_SECONDS,
    IntegrityProof,
    integrity_version,
)
from backend.modules.ontology.timeseries.summary_worker_lease import SummaryWorkerLease
from backend.workers import runtime


@dramatiq.actor(
    queue_name="ontology_summary", max_retries=0, time_limit=300_000, notify_shutdown=True
)
def verify_summary_integrity(
    project: str,
    tenant: str | None,
    project_branch_id: str | None,
    property_names: list[str],
    mapping_ids: list[str],
    expected_version: str,
    token: str,
) -> None:
    project_id = uuid.UUID(project)
    tenant_id = uuid.UUID(tenant) if tenant else None
    branch_id = resolve_project_branch_argument(project_branch_id)
    proof = IntegrityProof(
        project_id,
        tenant_id,
        branch_id,
        frozenset(property_names),
        frozenset(uuid.UUID(mapping_id) for mapping_id in mapping_ids),
        expected_version,
    )
    client = cache_client()
    lease = SummaryWorkerLease(client, proof.lease_key, token=token)
    if not lease.adopt():
        return
    with tenant_scope(tenant_id), selected_branch_scope(branch_id):
        try:
            with runtime.get_session() as session:
                if branch_id is not None and not project_branch_is_active(session, branch_id):
                    return
                if (
                    branch_id is not None
                    and not session.execute(
                        text(
                            "SELECT EXISTS (SELECT 1 FROM project_branches WHERE id=:branch "
                            "AND project_id=:project "
                            "AND tenant_id IS NOT DISTINCT FROM CAST(:tenant AS uuid))"
                        ),
                        {"branch": branch_id, "project": project_id, "tenant": tenant_id},
                    ).scalar_one()
                ):
                    return
                exists = session.execute(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM projects WHERE id=:project "
                        "AND tenant_id IS NOT DISTINCT FROM CAST(:tenant AS uuid))"
                    ),
                    {"project": project_id, "tenant": tenant_id},
                ).scalar_one()
                if not exists:
                    return
                if integrity_version(session, project_id) != expected_version:
                    return
                incomplete = session.execute(
                    INCOMPLETE_COHORT_INPUTS_QUERY,
                    {
                        "project_id": project_id,
                        "tenant_id": tenant_id,
                        "branch_id": branch_id,
                        "property_names": property_names,
                        "skip_observations": True,
                        "admitted_mapping_ids": list(proof.mapping_ids),
                    },
                ).scalar_one()
                if integrity_version(session, project_id) == expected_version:
                    lease.publish(
                        proof.key, "incomplete" if incomplete else "complete", _TTL_SECONDS
                    )
        finally:
            lease.release()
