"""Type filters discover the complete readable vocabulary without record totals."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import event, text

from backend.core.db.owner_operations import analyze_table
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_type_vocabulary import readable_entity_type_names
from backend.modules.ontology.identity_resolution.revisions.revision_effective_store import (
    invalidate_effective_memberships,
    persist_effective_memberships,
)
from backend.modules.permissions import add_member
from backend.modules.permissions.disclosure import public_disclosure
from backend.tests.api.ontology.test_ontology_entity_property_filters import _add_entity
from backend.tests.support.guest_access import define_dimension, restrict_entity, restrict_operation

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _names(session, project):
    with tenant_scope(project.tenant_id):
        return readable_entity_type_names(
            session, project_id=project.id, tenant_id=project.tenant_id, world_only=False
        )


def test_type_options_do_not_count_records_and_include_unregistered_types(
    admin_client, db_session, project, monkeypatch
):
    _add_entity(db_session, project, name="Alpha", entity_type="unregistered")
    _add_entity(db_session, project, name="Beta", entity_type="another_type")

    def refuse_counts(*args, **kwargs):
        pytest.fail("Filter vocabulary must not count the entire record population")

    monkeypatch.setattr(
        "backend.api.ontology.entity_facets.active_entity_aggregates_by_type", refuse_counts
    )
    response = admin_client.get(
        "/api/ontology/entities/facets",
        params={
            "project_id": str(project.id),
            "include_all": "true",
            "include_properties": "false",
            "include_type_counts": "false",
        },
    )
    assert response.status_code == 200, response.text
    types = response.json()["entity_types"]
    assert [row["name"] for row in types] == ["another_type", "unregistered"]
    assert all(row["count"] is None and row["latest_at"] is None for row in types)


def test_vocabulary_omits_unreadable_archived_and_other_branch_types(
    db_session, project, normal_user
):
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    other = Project(tenant_id=project.tenant_id, name="Other project", owner_id=project.owner_id)
    db_session.add(other)
    db_session.commit()
    _add_entity(db_session, other, name="Other", entity_type="other_project_type")
    public = _add_entity(db_session, project, name="Public", entity_type="visible")
    secret = _add_entity(db_session, project, name="Secret", entity_type="classified")
    archived = _add_entity(db_session, project, name="Old", entity_type="archived")
    archived.archived_at = datetime.now(UTC)
    branch = ProjectBranch(
        tenant_id=project.tenant_id, project_id=project.id, name="Private branch"
    )
    db_session.add_all([archived, branch])
    db_session.flush()
    private = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=branch.id,
        entity_type="zz_branch_only",
        canonical_name="Branch record",
    )
    with selected_branch_scope(branch.id):
        db_session.add(private)
        db_session.commit()
    keys = define_dimension(db_session, project, "visibility", ["restricted"])
    restrict_entity(db_session, keys, secret.id, "restricted")
    # Being unable to count an otherwise readable record must not disable
    # filtering that record. The uncounted vocabulary discloses no totals.
    restrict_operation(db_session, keys, "entity", public.id, "aggregate", "restricted")
    with principal_scope(AccessPrincipal("user", str(normal_user.id))):
        assert _names(db_session, project) == ["visible"]
        with selected_branch_scope(branch.id):
            assert _names(db_session, project) == ["visible", "zz_branch_only"]


def test_uncounted_type_options_keep_public_embed_restrictions(db_session, project):
    _add_entity(db_session, project, name="Public", entity_type="public_type")
    internal = _add_entity(db_session, project, name="Internal", entity_type="internal_type")
    keys = define_dimension(db_session, project, "release", ["staff"])
    restrict_operation(db_session, keys, "entity", internal.id, "embed", "staff")
    assert _names(db_session, project) == ["internal_type", "public_type"]
    with public_disclosure():
        assert _names(db_session, project) == ["public_type"]


@pytest.mark.parametrize("certified", [False, True])
def test_vocabulary_preserves_active_revision_and_self_overrides(db_session, project, certified):
    canonical = _add_entity(db_session, project, name="Canonical", entity_type="survivor")
    member = _add_entity(db_session, project, name="Merged", entity_type="retired_only")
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
    project.active_entity_graph_revision_id = revision.id
    db_session.add_all(
        [
            project,
            EntityGraphRevisionMembership(
                tenant_id=project.tenant_id,
                project_id=project.id,
                revision_id=revision.id,
                canonical_entity_id=canonical.id,
                member_entity_id=member.id,
                membership_status="merged",
            ),
            EntityGraphRevisionMembership(
                tenant_id=project.tenant_id,
                project_id=project.id,
                revision_id=revision.id,
                canonical_entity_id=canonical.id,
                member_entity_id=canonical.id,
                membership_status="merged",
            ),
        ]
    )
    db_session.flush()
    if certified:
        persist_effective_memberships(db_session, revision=revision)
    else:
        invalidate_effective_memberships(db_session, revision_ids=[revision.id])
    assert _names(db_session, project) == ["survivor"]


def _nodes(plan):
    yield plan
    for child in plan.get("Plans", []):
        yield from _nodes(child)


def test_type_seeks_do_not_scan_every_duplicate_record(db_session, project):
    db_session.execute(
        text("""
        INSERT INTO entities(id, tenant_id, project_id, entity_type, canonical_name,
                             created_at, updated_at)
        SELECT gen_random_uuid(), :tenant, :project, 'type_' || (i % 20)::text,
               'Record ' || i::text, now(), now()
        FROM generate_series(1, 20000) i
    """),
        {"tenant": project.tenant_id, "project": project.id},
    )
    captured = []
    connection = db_session.connection()
    analyze_table(connection, "entities")

    def capture(_connection, _cursor, statement, parameters, _context, _many):
        if "readable_type_arm_0" in statement:
            captured.append((statement, parameters))

    event.listen(connection, "before_cursor_execute", capture)
    try:
        assert set(_names(db_session, project)) == {f"type_{i}" for i in range(20)}
    finally:
        event.remove(connection, "before_cursor_execute", capture)
    assert len(captured) == 1
    statement, parameters = captured[0]
    plan = connection.exec_driver_sql(
        "EXPLAIN (ANALYZE, FORMAT JSON) " + statement, parameters
    ).scalar_one()[0]["Plan"]
    scans = [node for node in _nodes(plan) if node.get("Relation Name") == "entities"]
    visited = sum(
        (
            node["Actual Rows"]
            + node.get("Rows Removed by Filter", 0)
            + node.get("Rows Removed by Index Recheck", 0)
        )
        * node["Actual Loops"]
        for node in scans
    )
    assert visited <= 40, f"Type vocabulary read {visited} rows for 20 types"
