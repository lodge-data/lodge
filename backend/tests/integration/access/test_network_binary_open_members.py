"""Shared packed populations never expand with viewer grants or operation permissions."""

import json
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from backend.core.middleware.principal_context import AccessPrincipal
from backend.core.network.projections import materialize_network_graph_projection
from backend.core.network.projections.binary.exclusion import projection_artifact_exclusion
from backend.core.network.projections.binary.read_authority import prepare_binary_read
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.tests.integration.branches.branch_merge_helpers import new_branch
from backend.tests.integration.access.test_operation_runs_access import _as
from backend.tests.integration.access.test_operation_runs_access import member as member
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    owner_role,
    restrict_operation,
)
from backend.tests.unit.network.test_network_graph_geo_projection import geo_project as geo_project

pytestmark = pytest.mark.integration


def _members(session, projection, kind="entity"):
    return set(
        session.scalars(
            text("SELECT lodge_network_binary_open_members(:id,:kind)"),
            {"id": projection.id, "kind": kind},
        )
    )


@pytest.fixture
def graph(db_session, project, member, geo_project):
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    identifiers = {name: row.id for name, row in geo_project.items()}
    keys = define_dimension(db_session, project, "packed-operations", ["staff"])
    restrict_operation(db_session, keys, "entity", identifiers["prime"], "write", "staff")
    with _as(project, member):
        yield projection, identifiers, keys


def test_runtime_sql_requires_exact_server_admitted_projection(db_session, graph):
    projection, identifiers, keys = graph
    assert _members(db_session, projection) == set()
    assert (
        db_session.scalar(
            text("SELECT lodge_network_binary_admission_identity(:id)"), {"id": projection.id}
        )
        is None
    )
    prepare_binary_read(db_session, projection)
    assert _members(db_session, projection) == set(identifiers.values())
    payload = db_session.scalar(text("SELECT current_setting('lodge.network_binary_payload')"))
    forged = json.loads(payload)
    forged["exp"] += 1
    db_session.execute(
        text("SELECT set_config('lodge.network_binary_payload',:payload,true)"),
        {"payload": json.dumps(forged)},
    )
    assert _members(db_session, projection) == set()
    with pytest.raises(DBAPIError), db_session.begin_nested():
        db_session.execute(
            text("SELECT lodge_private.network_binary_blocked_targets(:p,'entity')"),
            {"p": projection.project_id},
        )


@pytest.mark.parametrize("operation", ["aggregate", "embed"])
def test_operation_requirement_excludes_nodes_and_incident_edges_even_when_granted(
    db_session, project, member, graph, operation
):
    projection, identifiers, keys = graph
    prepare_binary_read(db_session, projection)
    before = projection_artifact_exclusion(db_session, projection=projection)
    assert len(_members(db_session, projection, "relationship")) == 2
    restrict_operation(db_session, keys, "entity", identifiers["dallas"], operation, "staff")
    after = projection_artifact_exclusion(db_session, projection=projection)
    assert before.token != after.token
    assert after.count == 1 and after.edge_count == 2
    assert identifiers["dallas"] not in _members(db_session, projection)
    assert _members(db_session, projection, "relationship") == set()
    grant_principal(db_session, keys, AccessPrincipal("user", str(member.id)), "staff")
    assert identifiers["dallas"] not in _members(db_session, projection)
    assert _members(db_session, projection, "relationship") == set()


@pytest.mark.parametrize("operation", ["aggregate", "embed"])
def test_relationship_own_operation_requirement_is_not_overridden_by_open_endpoints(
    db_session, graph, operation
):
    projection, identifiers, keys = graph
    prepare_binary_read(db_session, projection)
    relationships = _members(db_session, projection, "relationship")
    selected = next(iter(relationships))
    restrict_operation(db_session, keys, "relationship", selected, operation, "staff")
    assert _members(db_session, projection) == set(identifiers.values())
    assert _members(db_session, projection, "relationship") == relationships - {selected}


@pytest.mark.parametrize("kind", ["entity", "relationship"])
def test_property_mirror_population_is_identical_for_granted_reader_and_owner(
    db_session, member, graph, kind
):
    from backend.modules.assets.types import AssetKind
    from backend.modules.permissions.data_access.property_values import set_rule_properties
    from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement

    projection, identifiers, keys = graph
    prepare_binary_read(db_session, projection)
    before_nodes = _members(db_session, projection)
    before_edges = _members(db_session, projection, "relationship")
    identifier = identifiers["dallas"] if kind == "entity" else next(iter(before_edges))
    with owner_role(db_session):
        set_rule_properties(
            db_session,
            projection.project_id,
            AssetKind(kind),
            identifier,
            uuid.uuid4(),
            {
                "protected": AccessRequirements(
                    frozenset({ScopeRequirement(keys.dimension, frozenset({keys.keys["staff"]}))})
                )
            },
        )
    expected_nodes = before_nodes - {identifier} if kind == "entity" else before_nodes
    expected_edges = set() if kind == "entity" else before_edges - {identifier}

    def check():
        assert _members(db_session, projection) == expected_nodes
        assert _members(db_session, projection, "relationship") == expected_edges
        exclusion = projection_artifact_exclusion(db_session, projection=projection)
        assert exclusion.count == projection.node_count - len(expected_nodes)
        assert exclusion.edge_count == projection.edge_count - len(expected_edges)

    check()
    grant_principal(db_session, keys, AccessPrincipal("user", str(member.id)), "staff")
    check()
    with owner_role(db_session):
        check()


def test_hold_without_an_immutable_tuple_closes_shared_members(db_session, graph):
    projection, identifiers, keys = graph
    prepare_binary_read(db_session, projection)
    before = projection_artifact_exclusion(db_session, projection=projection)
    with owner_role(db_session):
        db_session.execute(
            text(
                "INSERT INTO lodge_private.access_record_holds(project_id,target_kind,target_id,"
                "operations) VALUES(:p,'entity',:id,ARRAY['aggregate'])"
            ),
            {"p": projection.project_id, "id": identifiers["dallas"]},
        )
    after = projection_artifact_exclusion(db_session, projection=projection)
    assert before.token != after.token
    assert after.count == 1 and after.edge_count == 2
    assert identifiers["dallas"] not in _members(db_session, projection)
    assert _members(db_session, projection, "relationship") == set()


def test_a_pending_classifier_leaves_shared_members_as_committed(db_session, graph):
    """Members stay shared under their committed requirement until the rule applies (0888)."""
    projection, identifiers, keys = graph
    prepare_binary_read(db_session, projection)
    before = projection_artifact_exclusion(db_session, projection=projection)
    nodes, edges = (
        _members(db_session, projection),
        _members(db_session, projection, "relationship"),
    )
    assert nodes
    with owner_role(db_session):
        db_session.execute(
            text(
                "INSERT INTO access_rules(project_id,tenant_id,kind,name,definition) "
                "VALUES(:p,:t,'classification','Pending packed classification',"
                "CAST(:definition AS jsonb))"
            ),
            {
                "p": projection.project_id,
                "t": projection.tenant_id,
                "definition": json.dumps(
                    {
                        "kind": "classification",
                        "selector": {"asset_kinds": ["entity"]},
                        "operations": ["aggregate"],
                    }
                ),
            },
        )
    after = projection_artifact_exclusion(db_session, projection=projection)
    assert before.token != after.token
    assert (after.count, after.edge_count) == (before.count, before.edge_count)
    assert _members(db_session, projection) == nodes
    assert _members(db_session, projection, "relationship") == edges


def test_logical_copy_uses_its_logical_operation_requirement(db_session, graph):
    projection, identifiers, keys = graph
    logical_id = uuid.uuid4()
    with owner_role(db_session):
        db_session.execute(
            text(
                "INSERT INTO lodge_private.logical_asset_access"
                "(project_id,asset_kind,logical_asset_id) "
                "VALUES(:p,'entity',:logical)"
            ),
            {"p": projection.project_id, "logical": logical_id},
        )
        db_session.execute(
            text(
                "UPDATE lodge_private.asset_access_instances SET logical_asset_id=:logical "
                "WHERE project_id=:p AND asset_kind='entity' AND asset_id=:id"
            ),
            {"p": projection.project_id, "logical": logical_id, "id": identifiers["dallas"]},
        )
    restrict_operation(db_session, keys, "entity", identifiers["dallas"], "aggregate", "staff")
    prepare_binary_read(db_session, projection)
    assert identifiers["dallas"] not in _members(db_session, projection)
    assert _members(db_session, projection, "relationship") == set()


def test_bundled_own_operation_requirement_is_excluded(db_session, project, member):
    from backend.tests.integration.network.network_bundled_fixtures import _seed

    *_, bundled_id = _seed(db_session, project, None)
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    keys = define_dimension(db_session, project, "packed-bundle-operations", ["staff"])
    restrict_operation(db_session, keys, "relationship", bundled_id, "write", "staff")
    with _as(project, member):
        prepare_binary_read(db_session, projection)
        assert bundled_id in _members(db_session, projection, "relationship")
        restrict_operation(db_session, keys, "relationship", bundled_id, "aggregate", "staff")
        assert bundled_id not in _members(db_session, projection, "relationship")
        grant_principal(db_session, keys, AccessPrincipal("user", str(member.id)), "staff")
        assert bundled_id not in _members(db_session, projection, "relationship")


def test_operation_only_changes_rotate_clock_across_real_transactions(engine, owner_engine):
    from sqlmodel import Session

    from backend.core.middleware.principal_context import principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.models.access.users import User
    from backend.models.knowledge.entities import Entity
    from backend.models.projects.projects import Project
    from backend.models.workspaces.network_graph_projections import (
        NetworkGraphProjection,
        NetworkGraphProjectionNode,
    )
    from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID

    with Session(owner_engine) as writer:
        user = User(
            tenant_id=DEFAULT_TEST_TENANT_ID,
            email=f"clock-{uuid.uuid4().hex}@test.local",
            display_name="Clock owner",
            is_active=True,
        )
        writer.add(user)
        writer.flush()
        project = Project(tenant_id=DEFAULT_TEST_TENANT_ID, name="Packed clock", owner_id=user.id)
        writer.add(project)
        writer.flush()
        entity = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="record",
            canonical_name="Clock record",
        )
        projection = NetworkGraphProjection(
            tenant_id=project.tenant_id,
            project_id=project.id,
            graph_signature="clock-test",
            layout_algorithm="test",
            node_count=1,
        )
        writer.add_all([entity, projection])
        writer.flush()
        writer.add(
            NetworkGraphProjectionNode(
                tenant_id=project.tenant_id,
                projection_id=projection.id,
                entity_id=entity.id,
                x=0,
                y=0,
                lod_rank=0,
            )
        )
        writer.flush()
        keys = define_dimension(writer, project, "clock-operations", ["staff"])
        restrict_operation(writer, keys, "entity", entity.id, "write", "staff")
        user_id, entity_id, projection_id, project_id = (
            user.id,
            entity.id,
            projection.id,
            project.id,
        )
        writer.commit()
    try:

        def identity():
            with (
                tenant_scope(DEFAULT_TEST_TENANT_ID),
                principal_scope(AccessPrincipal("user", str(user_id))),
            ):
                with Session(engine) as reader:
                    current = reader.get(NetworkGraphProjection, projection_id)
                    prepare_binary_read(reader, current)
                    return reader.scalar(
                        text("SELECT lodge_network_binary_admission_identity(:id)"),
                        {"id": projection_id},
                    )

        before = identity()
        with Session(owner_engine) as writer:
            restrict_operation(
                writer, keys, "entity", entity_id, "aggregate", "staff", property_name="score"
            )
            writer.commit()
        assert before and identity() != before
    finally:
        with Session(owner_engine) as writer:
            writer.execute(text("DELETE FROM projects WHERE id=:id"), {"id": project_id})
            writer.execute(text("DELETE FROM users WHERE id=:id"), {"id": user_id})
            writer.commit()


def test_savepoint_rollback_never_reaccepts_an_aborted_policy_token(db_session, graph):
    projection, identifiers, keys = graph
    before = projection_artifact_exclusion(db_session, projection=projection)
    savepoint = db_session.begin_nested()
    restrict_operation(db_session, keys, "entity", identifiers["dallas"], "aggregate", "staff")
    changed = projection_artifact_exclusion(db_session, projection=projection)
    assert changed.token != before.token and changed.count == 1
    savepoint.rollback()
    restored = projection_artifact_exclusion(db_session, projection=projection)
    assert restored == before and restored.token != changed.token
    assert identifiers["dallas"] in _members(db_session, projection)


def test_admission_proof_cannot_be_reused_by_another_tenant_or_actor(db_session, graph):
    projection, identifiers, keys = graph
    prepare_binary_read(db_session, projection)
    before = projection_artifact_exclusion(db_session, projection=projection)
    for setting in ("lodge.tenant_id", "lodge.principal_id"):
        prior = db_session.scalar(text("SELECT current_setting(:setting)"), {"setting": setting})
        db_session.execute(
            text("SELECT set_config(:setting,:other,true)"),
            {"setting": setting, "other": str(uuid.uuid4())},
        )
        assert (
            db_session.scalar(
                text("SELECT lodge_network_binary_admission_identity(:id)"), {"id": projection.id}
            )
            is None
        )
        assert _members(db_session, projection) == set()
        db_session.execute(
            text("SELECT set_config(:setting,:prior,true)"), {"setting": setting, "prior": prior}
        )
    assert projection_artifact_exclusion(db_session, projection=projection) == before


@pytest.fixture
def branches(db_session, project):
    return new_branch(db_session, project), new_branch(db_session, project)


def test_branch_without_its_own_projection_reads_mains(db_session, branches, graph):
    """A branch renders Main's projection until it has its own (store fallback)."""
    checked_out, _sibling = branches
    projection, identifiers, _keys = graph
    assert projection.project_branch_id is None
    with project_branch_scope(checked_out.id):
        prepare_binary_read(db_session, projection)
        assert _members(db_session, projection) == set(identifiers.values())


def test_branch_never_reads_a_sibling_branch_projection(db_session, branches, graph):
    checked_out, sibling = branches
    projection, _identifiers, _keys = graph
    sibling_projection = NetworkGraphProjection(
        id=uuid.uuid4(),
        project_id=projection.project_id,
        tenant_id=projection.tenant_id,
        project_branch_id=sibling.id,
    )
    with project_branch_scope(checked_out.id), pytest.raises(PermissionError):
        prepare_binary_read(db_session, sibling_projection)
    with pytest.raises(PermissionError):
        prepare_binary_read(db_session, sibling_projection)
