"""Complete relationship-filtered pages retain edge and endpoint governance."""

import re
import uuid

import pytest
from sqlmodel import select

from backend.models.access.users import User
from backend.modules.ontology.entity_ordering import parse_entity_order
from backend.modules.ontology.entity_visibility import entity_visibility
from backend.modules.ontology.related_entity_visibility import related_entity_visibility
from backend.tests.integration.access.test_operation_runs_access import _as
from backend.tests.integration.network.network_bundled_fixtures import _seed
from backend.tests.support.guest_access import define_dimension, grant_principal, restrict_record

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _visible(session, project, direction, relationship_type="plays"):
    base = entity_visibility(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    return related_entity_visibility(
        base,
        relationship_type=relationship_type,
        direction=direction,
    )


def test_related_pages_include_bundled_edges_and_deduplicate(db_session, project):
    source, target, other, *_ = _seed(db_session, project, None)
    outgoing = _visible(db_session, project, "outgoing")
    assert "r.to_entity_id = ANY(ARRAY(SELECT entity_id FROM entity_members))" in (
        outgoing.with_clause
    )
    assert "bundle.target_entity_ids && ARRAY(SELECT entity_id FROM entity_members)" in (
        outgoing.with_clause
    )
    order = parse_entity_order("name", definitions_by_name={})
    assert outgoing.count() == 1
    assert [row.entity_id for row in outgoing.page(order=order, limit=1)] == [source.id]
    incoming = _visible(db_session, project, "incoming")
    assert "r.from_entity_id = ANY(ARRAY(SELECT entity_id FROM entity_members))" in (
        incoming.with_clause
    )
    assert "bundle.source_entity_id = ANY(ARRAY(SELECT entity_id FROM entity_members))" in (
        incoming.with_clause
    )
    assert incoming.count() == 2
    first = incoming.page(order=order, limit=1)
    second = incoming.page(order=order, cursor_entity_id=first[0].entity_id, limit=1)
    assert {row.entity_id for row in first + second} == {target.id, other.id}


def test_related_copy_expansion_keeps_the_branch_lookup_parameterized(db_session, project):
    _seed(db_session, project, None)
    visibility = _visible(db_session, project, "outgoing")
    copy_expansion = visibility.with_clause.split("entity_members AS MATERIALIZED", maxsplit=1)[
        1
    ].split("relationship_type_mappings", maxsplit=1)[0]
    assert "JOIN LATERAL" in copy_expansion
    assert "branch_copy.logical_resource_id = member.entity_id" in copy_expansion
    assert "OFFSET 0" in copy_expansion


@pytest.mark.parametrize("blocked", ["edge", "source", "target"])
def test_related_pages_do_not_disclose_protected_membership(db_session, project, blocked):
    _, target, other, _, physical, _ = _seed(db_session, project, None)
    row = {"edge": physical, "source": target, "target": other}[blocked]
    keys = define_dimension(db_session, project, "related-membership", ["staff"])
    restrict_record(
        db_session,
        keys,
        "entity_relationships" if blocked == "edge" else "entities",
        row.id,
        "staff",
    )
    owner = db_session.get(User, project.owner_id)
    with _as(project, owner) as principal:
        for direction in ("incoming", "outgoing"):
            hidden = _visible(db_session, project, direction, "knows")
            assert hidden.count() == 0
            assert (
                hidden.page(order=parse_entity_order(None, definitions_by_name={}), limit=10) == []
            )
        grant_principal(db_session, keys, principal, "staff")
        for direction in ("incoming", "outgoing"):
            assert _visible(db_session, project, direction, "knows").count() == 1


def test_missing_relationship_type_is_empty(db_session, project):
    _seed(db_session, project, None)
    assert _visible(db_session, project, "outgoing", "missing").count() == 0


def test_related_pages_do_not_cross_branch_scope(db_session, project):
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.project_branches import ProjectBranch

    branches = [
        ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name=name)
        for name in ("Related directory", "Other branch")
    ]
    db_session.add_all(branches)
    db_session.flush()
    source, target, other, *_ = _seed(db_session, project, branches[0].id)
    order = parse_entity_order(None, definitions_by_name={})
    with selected_branch_scope(branches[0].id):
        assert [
            row.entity_id
            for row in _visible(db_session, project, "outgoing").page(order=order, limit=10)
        ] == [source.id]
        assert {
            row.entity_id
            for row in _visible(db_session, project, "incoming").page(order=order, limit=10)
        } == {target.id, other.id}
    for branch_id in (None, branches[1].id):
        with selected_branch_scope(branch_id):
            for direction in ("incoming", "outgoing"):
                visibility = _visible(db_session, project, direction)
                assert visibility.count() == 0
                assert visibility.page(order=order, limit=10) == []


def test_large_related_branch_scope_carries_its_materialized_change_set(
    db_session, project, monkeypatch
):
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.project_branches import ProjectBranch
    from tests.unit.ontology.test_identity_resolution_revision_activation import _merge_pairs

    source, target, other, *_ = _seed(db_session, project, None)
    revision, _, _ = _merge_pairs(db_session, project, pairs=1)
    monkeypatch.setattr(
        "backend.modules.ontology.entity_visibility.active_entity_graph_revision_id",
        lambda _session, *, project_id: revision.id,
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Large related directory",
    )
    db_session.add(branch)
    db_session.commit()
    related_ids = [target.id, other.id, *(uuid.uuid4() for _ in range(511))]
    source_ids = [source.id, *(uuid.uuid4() for _ in range(512))]
    with selected_branch_scope(branch.id):
        base = entity_visibility(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_ids=source_ids,
        )
        visible = related_entity_visibility(
            base,
            relationship_type="plays",
            direction="outgoing",
            related_entity_ids=related_ids,
        )
        assert "related_branch_entity_changes AS MATERIALIZED" in visible.with_clause
        assert len(re.findall(r"(?m)^\s*revision_chain AS", visible.with_clause)) == 1
        assert visible.with_clause.count("related_revision_chain AS") == 1
        assert "JOIN related_effective_revision_memberships membership" in visible.with_clause
        assert "branch_entity_changes AS MATERIALIZED" in visible.with_clause
        assert visible.count() == 1
        assert [
            row.entity_id
            for row in visible.page(
                order=parse_entity_order("name", definitions_by_name={}), limit=10
            )
        ] == [source.id]


def test_large_related_post_matches_selected_branch_copy_endpoint(
    admin_client, db_session, project
):
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.project_branches import ProjectBranch
    from backend.modules.project_branches.copy_on_write import ensure_working_copy

    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Large branch-copy related cohort",
    )
    db_session.add(branch)
    db_session.flush()
    source, target, *_ = _seed(db_session, project, branch.id)
    with selected_branch_scope(branch.id):
        target_copy = ensure_working_copy(
            db_session, target, resource_kind="entity", display_name=target.canonical_name
        )
        from backend.models.project_branches import ProjectBranchChange

        change = db_session.exec(
            select(ProjectBranchChange).where(
                ProjectBranchChange.branch_id == branch.id,
                ProjectBranchChange.resource_id == target_copy.id,
            )
        ).one()
        # Tenantless project rows remain valid legacy branch state. The small
        # correlated lookup already honors them; the set-based path must too.
        change.tenant_id = None
        db_session.add(change)
        db_session.flush()
        params = {
            "project_id": str(project.id),
            "relationship_type": "plays",
            "include_total": "true",
            "limit": 10,
        }
        headers = {"X-Lodge-Branch-Id": str(branch.id)}
        small = admin_client.post(
            "/api/ontology/entities/page",
            params=params,
            json={"entity_ids": [str(target_copy.id)]},
            headers=headers,
        )
        assert small.status_code == 200, small.text
        assert [row["id"] for row in small.json()["items"]] == [str(source.id)]
        assert small.json()["total"] == 1
        large = admin_client.post(
            "/api/ontology/entities/page",
            params=params,
            json={"entity_ids": [str(target_copy.id), *(str(uuid.uuid4()) for _ in range(512))]},
            headers=headers,
        )
        assert large.status_code == 200, large.text
        assert [row["id"] for row in large.json()["items"]] == [str(source.id)]
        assert large.json()["total"] == 1


def test_project_cohort_uses_only_selected_branch_copies(db_session, project):
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.project_branches import ProjectBranch
    from backend.modules.project_branches.copy_on_write import ensure_working_copy

    source, target, other, *_ = _seed(db_session, project, None)
    branches = [
        ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name=name)
        for name in ("Selected copies", "Unselected copies")
    ]
    db_session.add_all(branches)
    db_session.flush()
    copies = {}
    for branch in branches:
        with selected_branch_scope(branch.id):
            copies[branch.id] = [
                ensure_working_copy(
                    db_session, row, resource_kind="entity", display_name=row.canonical_name
                ).id
                for row in (source, target, other)
            ]
            db_session.flush()
    order = parse_entity_order("name", definitions_by_name={})
    for branch_id in (None, *(branch.id for branch in branches)):
        expected = copies.get(branch_id, [source.id, target.id, other.id])
        with selected_branch_scope(branch_id):
            for direction, ids in (("outgoing", expected[:1]), ("incoming", expected[1:])):
                batch = _visible(db_session, project, direction)
                actual = batch.page(order=order, limit=10)
                assert {row.entity_id for row in actual} == set(ids)
                assert batch.count() == len(ids)


def test_bundled_overlap_retains_physical_record_restriction(db_session, project):
    _, target, other, overlap, *_ = _seed(db_session, project, None)
    keys = define_dimension(db_session, project, "overlap", ["staff"])
    restrict_record(db_session, keys, "entity_relationships", overlap.id, "staff")
    incoming = _visible(db_session, project, "incoming")
    rows = incoming.page(order=parse_entity_order(None, definitions_by_name={}), limit=10)
    assert incoming.count() == 1
    assert [row.entity_id for row in rows] == [other.id]
    assert target.id not in {row.entity_id for row in rows}


def test_related_api_filters_both_endpoints_before_pagination(
    admin_client, db_session, project, monkeypatch
):
    import backend.modules.ontology.entity_visibility as visibility_module
    from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
    from backend.modules.ontology.property_values.service import sync_entity_property_values

    original = visibility_module.property_filter_text_clauses
    planning = []

    def observed(*args, **kwargs):
        planning.append(kwargs.get("preserve_entity_scope", False))
        return original(*args, **kwargs)

    monkeypatch.setattr(visibility_module, "property_filter_text_clauses", observed)

    source, target, other, *_ = _seed(db_session, project, None)
    db_session.add_all(
        [
            OntologyPropertyDefinition(
                project_id=project.id, tenant_id=project.tenant_id, name=name, value_type="string"
            )
            for name in ("role", "gender")
        ]
    )
    db_session.flush()
    for row, properties in (
        (source, {"role": "coach"}),
        (target, {"gender": "FEMALE"}),
        (other, {"gender": "MALE"}),
    ):
        row.properties = properties
        db_session.add(row)
        db_session.flush()
        sync_entity_property_values(db_session, row)
    db_session.commit()
    params = {
        "project_id": str(project.id),
        "relationship_type": "plays",
        "prop": "role:eq:coach",
        "related_prop": "gender:eq:FEMALE",
        "limit": 1,
        "include_total": True,
        "search": "Source",
    }
    response = admin_client.get("/api/ontology/entities/page", params=params)
    assert response.status_code == 200, response.text
    page = response.json()
    assert [row["id"] for row in page["items"]] == [str(source.id)]
    assert page["total"] == 1 and not page["has_more"]
    params.update(
        relationship_direction="incoming",
        prop="gender:eq:FEMALE",
        related_prop="role:eq:coach",
        search="Inherited",
    )
    response = admin_client.get("/api/ontology/entities/page", params=params)
    assert response.status_code == 200, response.text
    assert [row["id"] for row in response.json()["items"]] == [str(target.id)]
    assert planning == [False, True, False, True]


def test_related_api_requires_relationship_type(admin_client, project):
    response = admin_client.get(
        "/api/ontology/entities/page",
        params={
            "project_id": str(project.id),
            "related_entity_type": "person",
        },
    )
    assert response.status_code == 422


def test_related_post_uses_explicit_cohort_and_preserves_empty(admin_client, db_session, project):
    source, target, other, *_ = _seed(db_session, project, None)
    params = {
        "project_id": str(project.id),
        "relationship_type": "plays",
        "include_total": True,
        "limit": 1,
    }
    response = admin_client.post(
        "/api/ontology/entities/page", params=params, json={"entity_ids": [str(target.id)]}
    )
    assert response.status_code == 200, response.text
    assert [row["id"] for row in response.json()["items"]] == [str(source.id)]
    assert response.json()["total"] == 1
    response = admin_client.post(
        "/api/ontology/entities/page", params=params, json={"entity_ids": []}
    )
    assert response.status_code == 200, response.text
    assert response.json()["items"] == [] and response.json()["total"] == 0
    params["relationship_direction"] = "incoming"
    response = admin_client.post(
        "/api/ontology/entities/page", params=params, json={"entity_ids": [str(source.id)]}
    )
    assert response.status_code == 200, response.text
    assert response.json()["total"] == 2 and response.json()["has_more"]
    assert response.json()["items"][0]["id"] in {str(target.id), str(other.id)}


def test_related_post_cannot_import_a_foreign_cohort(admin_client, db_session, project):
    from backend.models.knowledge.entities import Entity, EntityRelationship
    from backend.models.projects.projects import Project

    source, *_ = _seed(db_session, project, None)
    foreign = Project(name="Foreign cohort", tenant_id=project.tenant_id, owner_id=project.owner_id)
    db_session.add(foreign)
    db_session.flush()
    target = Entity(
        project_id=foreign.id,
        tenant_id=foreign.tenant_id,
        entity_type="person",
        canonical_name="Foreign target",
    )
    db_session.add(target)
    db_session.flush()
    target_id = target.id
    # Access parents may share a tenant across projects; the read must still
    # exclude a related entity outside the selected project.
    db_session.add(
        EntityRelationship(
            project_id=project.id,
            tenant_id=project.tenant_id,
            from_entity_id=source.id,
            to_entity_id=target_id,
            relationship_type="plays",
            review_status="accepted",
        )
    )
    db_session.flush()
    db_session.commit()
    response = admin_client.post(
        "/api/ontology/entities/page",
        params={"project_id": str(project.id), "relationship_type": "plays", "include_total": True},
        json={"entity_ids": [str(target_id)]},
    )
    assert response.status_code == 200, response.text
    assert response.json()["items"] == [] and response.json()["total"] == 0
