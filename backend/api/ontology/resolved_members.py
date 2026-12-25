"""Assemble a cross-project identity from only the facts the requesting reader can open."""

from contextlib import ExitStack

from fastapi import HTTPException

from backend.api.deps import verify_project_capability
from backend.api.ontology.entity_read_policy import (
    enforce_entity_content_read,
    enforce_object_operation,
    record_entity_content_disclosure,
)
from backend.api.ontology.entity_ref_reads import read_entity_ref
from backend.core.ontology.owner_scope import owner_main_scope
from backend.modules.assets import AssetKind
from backend.modules.ontology.cross_project_resolution.members import neighboring_records
from backend.modules.ontology.record_rendering import render_entity
from backend.modules.permissions.data_access.record_admission import hidden_ids


def readable_identity_members(session, request, user, root, peer_project_id):
    """Walk through admitted members only. Keep each source's property values separate."""
    allowed_projects = {root.project_id, peer_project_id}
    visited = {root.id}
    records = {}
    frontier = {root.id}
    while frontier:
        following = set()
        for edge in neighboring_records(session, frontier, root.tenant_id):
            other, owner = (
                (edge.to_entity_id, edge.to_entity_project_id)
                if edge.from_entity_id in frontier
                else (edge.from_entity_id, edge.project_id)
            )
            if (
                other in visited
                or not {edge.project_id, edge.to_entity_project_id} <= allowed_projects
            ):
                continue
            try:
                with owner_main_scope(edge.project_id, session):
                    verify_project_capability(session, edge.project_id, user, "ontology.data.read")
                    enforce_entity_content_read(
                        session, edge.project_id, user, asset_kind="relationship", asset_id=edge.id
                    )
                    if hidden_ids(session, edge.project_id, AssetKind.RELATIONSHIP, [edge.id]):
                        continue
                with ExitStack() as stack:
                    member, _ = read_entity_ref(
                        session, stack, entity_id=other, project_id=owner, user=user
                    )
                    enforce_object_operation(
                        session,
                        member,
                        target_kind="entity",
                        operation="read",
                        not_found_detail="Entity not found",
                    )
                    enforce_entity_content_read(
                        session, owner, user, asset_kind="entity", asset_id=member.id
                    )
                    rendered = render_entity(session, member)
                    if rendered is None or member.archived_at is not None:
                        continue
                    record_entity_content_disclosure(
                        session,
                        request,
                        owner,
                        user,
                        asset_type="ontology_entity",
                        asset_id=member.id,
                        details={"read_via": "resolved_identity"},
                    )
                    records[member.id] = {
                        "id": member.id,
                        "project_id": owner,
                        "canonical_name": member.canonical_name,
                        "entity_type": member.entity_type,
                        "properties": rendered["properties"],
                    }
                    visited.update((member.id, other))
                    following.add(member.id)
            except HTTPException as exc:
                if exc.status_code not in (401, 403, 404, 410, 451):
                    raise
        frontier = following
    return [
        records[key] for key in sorted(records) if records[key]["project_id"] == peer_project_id
    ]
