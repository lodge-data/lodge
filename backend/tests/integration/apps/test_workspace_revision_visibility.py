"""Workspace pages preserve revision visibility through cache invalidation."""

from datetime import UTC, datetime

from sqlalchemy import event

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.modules.assets import AssetKind, count_project_assets, list_project_assets
from backend.modules.ontology.identity_resolution.revisions.revision_effective_store import (
    invalidate_effective_memberships,
    persist_effective_memberships,
)


def _nodes(node):
    yield node
    for child in node.get("Plans", []):
        yield from _nodes(child)


def test_workspace_revision_visibility_survives_certification_and_invalidation(db_session, project):
    canonical, member, independent = [
        Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            canonical_name=f"Matching {label}",
            entity_type="person",
        )
        for label in ("canonical", "member", "independent")
    ]
    db_session.add_all([canonical, member, independent])
    db_session.flush()
    revision = EntityGraphRevision(
        project_id=project.id,
        tenant_id=project.tenant_id,
        revision_number=1,
        status=GRAPH_REVISION_ACTIVE,
        source_kind="resolution_run",
        activated_at=datetime.now(UTC),
    )
    db_session.add(revision)
    db_session.flush()
    membership = EntityGraphRevisionMembership(
        project_id=project.id,
        tenant_id=project.tenant_id,
        revision_id=revision.id,
        canonical_entity_id=canonical.id,
        member_entity_id=member.id,
        membership_status="merged",
    )
    self_override = EntityGraphRevisionMembership(
        project_id=project.id,
        tenant_id=project.tenant_id,
        revision_id=revision.id,
        canonical_entity_id=independent.id,
        member_entity_id=independent.id,
        membership_status="merged",
    )
    project.active_entity_graph_revision_id = revision.id
    db_session.add_all([membership, self_override, project])
    db_session.flush()

    def visible():
        filters = dict(
            kinds=[AssetKind.ENTITY], entity_types=["person"], q="matching", q_refs=set()
        )
        rows = list_project_assets(db_session, project.id, include_asset_details=False, **filters)
        assert count_project_assets(db_session, project.id, **filters) == len(rows)
        return {row.id for row in rows}

    assert visible() == {canonical.id, independent.id}
    persist_effective_memberships(db_session, revision=revision)
    db_session.flush()
    captured = []
    connection = db_session.connection()

    def capture(_connection, _cursor, statement, parameters, _context, _many):
        if "SELECT workspace_candidates." in statement:
            captured.append((statement, parameters))

    event.listen(connection, "before_cursor_execute", capture)
    try:
        assert visible() == {canonical.id, independent.id}
    finally:
        event.remove(connection, "before_cursor_execute", capture)
    assert len(captured) == 1
    statement, parameters = captured[0]
    plan = connection.exec_driver_sql(
        "EXPLAIN (ANALYZE, FORMAT JSON) " + statement, parameters
    ).scalar_one()[0]["Plan"]
    fallback_scans = [
        node
        for node in _nodes(plan)
        if node.get("Relation Name") == "entity_graph_revision_memberships"
    ]
    assert fallback_scans
    assert all(node["Actual Loops"] == 0 for node in fallback_scans)
    entity_aliases = {
        node["Alias"] for node in _nodes(plan) if node.get("Relation Name") == "entities"
    }
    persisted_scans = [
        node
        for node in _nodes(plan)
        if node.get("Relation Name") == "entity_graph_effective_memberships"
        and node["Actual Loops"] > 0
    ]
    assert persisted_scans
    for scan in persisted_scans:
        predicate = scan.get("Index Cond", "") + scan.get("Filter", "")
        assert any(f"{alias}.id" in predicate for alias in entity_aliases), scan

    invalidate_effective_memberships(db_session, revision_ids=[revision.id])
    membership.canonical_entity_id = member.id
    db_session.add(membership)
    db_session.flush()
    assert visible() == {canonical.id, member.id, independent.id}
    persist_effective_memberships(db_session, revision=revision)
    db_session.flush()
    assert visible() == {canonical.id, member.id, independent.id}
