"""Branch classification cannot erase another copy's logical access floor."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.assets.edges import AssetEdge
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.project_branches import ProjectBranch
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.dependents import (
    entity_neighborhood,
    lineage_neighborhood,
)
from backend.modules.permissions.data_access.operation_requirements import denied_operations
from backend.modules.permissions.data_access.rule_store import create_rule
from backend.modules.permissions.data_access.rules import ClassificationRule
from backend.modules.project_branches.copy_on_write import (
    ensure_working_copy,
    record_branch_deletion,
)
from backend.tests.integration.access.test_access_classification_admission import _field_rule, _grant
from backend.tests.integration.access.test_access_rules_engine import (
    _actor,
    _authorized_input,
    _review_rule_inputs,
    _run,
)
from backend.tests.integration.branches.test_branch_data_access_inheritance import _copy
from backend.tests.support.data_access import access_fixture as access_fixture


def _admitted(engine, f, ids, operation):
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        found = set(
            session.scalars(text("SELECT id FROM entities WHERE project_id=:p"), {"p": f.project})
        )
        denied = denied_operations(
            session, f.project, AssetKind.ENTITY, [ids.source, ids.working], operation
        )
        return ids.source in found and ids.source not in denied


def _setup(engine, owner_engine, f, operation):
    ids = _copy(engine, owner_engine, f, classified=False)
    with Session(owner_engine) as session:
        session.execute(
            text(
                "UPDATE entities SET entity_type='person',properties=jsonb_build_object('team',"
                "CASE WHEN id=:main THEN 'first' ELSE 'second' END) WHERE id=ANY(:ids)"
            ),
            {"main": ids.source, "ids": [ids.source, ids.working]},
        )
        stored = _field_rule(session, f, operations=(operation,))
        _review_rule_inputs(session, f, stored.id)
        _grant(session, f, f.first)
        session.commit()
    _run(owner_engine)
    return ids, stored


@pytest.mark.parametrize("operation", ["read", "export"])
def test_each_branch_keeps_its_independent_rule_effect(
    engine, owner_engine, access_fixture, operation
):
    f = access_fixture
    ids, stored = _setup(engine, owner_engine, f, operation)
    assert not _admitted(engine, f, ids, operation), "Main key cannot bypass a stricter branch copy"
    with Session(owner_engine) as session:
        _grant(session, f, f.first, f.second)
        session.commit()
    assert _admitted(engine, f, ids, operation)
    with Session(owner_engine) as session:
        session.execute(
            text("SELECT lodge_private.enqueue_record(:t,:p,'entity',CAST(:id AS text))"),
            {"t": f.tenant, "p": f.project, "id": ids.source},
        )
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        _grant(session, f, f.first)
        session.commit()
    assert not _admitted(engine, f, ids, operation), (
        "refreshing Main must not withdraw its branch requirement"
    )
    with Session(owner_engine) as session:
        with _authorized_input(session, f, "entity", ids.working):
            session.execute(text("DELETE FROM entities WHERE id=:id"), {"id": ids.working})
        session.commit()
    _run(owner_engine)
    assert _admitted(engine, f, ids, operation), (
        "removing the branch withdraws only that copy's effect"
    )


def test_refreshing_main_cannot_release_unreviewed_branch_hold(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    ids, stored = _setup(engine, owner_engine, f, "read")
    with Session(owner_engine) as session:
        _grant(session, f, f.first, f.second)
        session.execute(
            text(
                "DELETE FROM lodge_private.access_input_evidence WHERE rule_id=:r AND target_id=:id"
            ),
            {"r": stored.id, "id": ids.working},
        )
        session.execute(
            text("SELECT lodge_private.hold_rule_access_record(:p,'entity',:id,:r)"),
            {"p": f.project, "id": ids.working, "r": stored.id},
        )
        for identifier in (ids.working, ids.source):
            session.execute(
                text("SELECT lodge_private.enqueue_record(:t,:p,'entity',CAST(:id AS text))"),
                {"t": f.tenant, "p": f.project, "id": identifier},
            )
        session.commit()
    _run(owner_engine)
    assert not _admitted(engine, f, ids, "read")
    with Session(owner_engine) as session:
        _review_rule_inputs(session, f, stored.id)
        session.commit()
    _run(owner_engine)
    assert _admitted(engine, f, ids, "read")


@pytest.mark.parametrize("domain", ["entity", "lineage"])
@pytest.mark.parametrize("depth", [1, 2])
@pytest.mark.parametrize("match", ["all", "any"])
def test_related_branch_inputs_resolve_working_copies_and_refresh_logical_dependents(
    engine, owner_engine, access_fixture, domain, depth, match
):
    f = access_fixture
    ids = _copy(engine, owner_engine, f, classified=False)
    with Session(owner_engine) as session:
        sibling = ProjectBranch(project_id=f.project, tenant_id=f.tenant, name="Other branch")
        session.add(sibling)
        session.flush()
        sibling_id = sibling.id
        previous = ids.source
        for index in range(depth):
            team = Entity(
                project_id=f.project,
                tenant_id=f.tenant,
                entity_type="team",
                canonical_name=f"Team {index}",
                properties={"team": "first"},
            )
            session.add(team)
            session.flush()
            if domain == "entity":
                session.add(
                    EntityRelationship(
                        project_id=f.project,
                        tenant_id=f.tenant,
                        from_entity_id=previous,
                        to_entity_id=team.id,
                        relationship_type="member_of",
                    )
                )
            else:
                session.add(
                    AssetEdge(
                        tenant_id=f.tenant,
                        upstream_kind="entity",
                        upstream_id=team.id,
                        downstream_kind="entity",
                        downstream_id=previous,
                        edge_type="derived_from",
                    )
                )
            previous = team.id
        team_id = previous
        session.commit()
    working_ids = []
    for branch, value in ((ids.branch, "second"), (sibling_id, "third")):
        with (
            tenant_scope(f.tenant),
            principal_scope(f.principal),
            selected_branch_scope(branch),
            Session(engine) as session,
        ):
            team = session.get(Entity, team_id)
            working = ensure_working_copy(
                session, team, resource_kind="entity", display_name=team.canonical_name
            )
            working.properties = {"team": value}
            session.add(working)
            session.commit()
            working_ids.append(working.id)
    working_id = working_ids[0]
    with Session(owner_engine) as session:
        stored = create_rule(
            session,
            f.project,
            _actor(f),
            name="Every inherited team",
            rule=ClassificationRule.model_validate(
                {
                    "selector": {"asset_kinds": ["entity"], "entity_types": ["record"]},
                    "scopes": [
                        {
                            "dimension_id": f.dimension,
                            "match": match,
                            "values": {
                                "source": "related",
                                "path": [
                                    {
                                        "domain": domain,
                                        "relationship_type": "member_of"
                                        if domain == "entity"
                                        else "derived_from",
                                        "direction": "outgoing"
                                        if domain == "entity"
                                        else "incoming",
                                    }
                                ]
                                * depth,
                                "value": {"source": "field", "path": ["properties", "team"]},
                            },
                        }
                    ],
                }
            ),
        )
        _review_rule_inputs(session, f, stored.id)
        _grant(session, f, f.first)
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        third = session.scalar(
            text("SELECT id FROM access_keys WHERE dimension_id=:dimension AND value='third'"),
            {"dimension": f.dimension},
        )
        assert third is not None, (
            "An inherited Main root must include the unchanged sibling branch view"
        )
        _grant(session, f, f.first, third)
        session.commit()
    assert not _admitted(engine, f, ids, "read"), (
        "The branch's inherited edge reaches its working team"
    )
    with Session(owner_engine) as session:
        _grant(session, f, f.first, f.second, third)
        session.commit()
    assert _admitted(engine, f, ids, "read")
    with Session(owner_engine) as session:
        reached = (
            entity_neighborhood(session, f.project, [working_id], depth)
            if domain == "entity"
            else {
                identifier
                for _, identifier in lineage_neighborhood(
                    session, f.project, [("entity", working_id)], depth
                )
            }
        )
        assert {ids.source, ids.working}.issubset(reached)
        with _authorized_input(session, f, "entity", working_id):
            session.execute(
                text(
                    "UPDATE entities SET properties=jsonb_build_object('team','first') WHERE id=:id"
                ),
                {"id": working_id},
            )
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        _grant(session, f, f.first, third)
        session.commit()
    assert _admitted(engine, f, ids, "read"), (
        "Reclassification must remove only the changed branch's old effect"
    )
    if (domain, depth, match) == ("entity", 1, "all"):
        with Session(owner_engine) as session:
            session.execute(
                text(
                    "DELETE FROM lodge_private.access_input_evidence "
                    "WHERE rule_id=:r AND target_id=:id"
                ),
                {"r": stored.id, "id": working_ids[1]},
            )
            session.execute(
                text("SELECT lodge_private.enqueue_record(:t,:p,'entity',CAST(:id AS text))"),
                {"t": f.tenant, "p": f.project, "id": ids.source},
            )
            session.commit()
        _run(owner_engine)
        assert not _admitted(engine, f, ids, "read"), "An unreviewed virtual view holds Main"
        with Session(owner_engine) as session:
            _review_rule_inputs(session, f, stored.id)
            session.commit()
        _run(owner_engine)
        assert _admitted(engine, f, ids, "read")
        with Session(owner_engine) as session:
            branch = ProjectBranch(project_id=f.project, tenant_id=f.tenant, name="Tombstone")
            session.add(branch)
            session.commit()
            tombstone_branch = branch.id
        with Session(owner_engine) as session, selected_branch_scope(tombstone_branch):
            with pytest.raises(DBAPIError, match="protected branch inputs"):
                record_branch_deletion(
                    session,
                    session.get(Entity, team_id),
                    resource_kind="entity",
                    display_name="Team",
                )
        with Session(owner_engine) as session, selected_branch_scope(tombstone_branch):
            with _authorized_input(session, f, "entity", team_id):
                record_branch_deletion(
                    session,
                    session.get(Entity, team_id),
                    resource_kind="entity",
                    display_name="Team",
                )
            session.commit()
        assert _admitted(engine, f, ids, "read"), (
            "A tombstone leaves dependents on their committed requirement until refresh"
        )
        _run(owner_engine)
        assert not _admitted(engine, f, ids, "read"), "An empty inherited scope fails closed"
    if (domain, depth, match) == ("entity", 1, "any"):
        with Session(owner_engine) as session:
            with _authorized_input(session, f, "entity", working_id):
                session.execute(text("DELETE FROM entities WHERE id=:id"), {"id": working_id})
            session.commit()
        assert _admitted(engine, f, ids, "read"), (
            "Deleting an unselected neighbor leaves its dependents committed until refresh"
        )
        _run(owner_engine)
        assert not _admitted(engine, f, ids, "read"), "An empty physical branch scope fails closed"
    if (domain, depth, match) == ("lineage", 1, "all"):
        with Session(owner_engine) as session:
            branch = ProjectBranch(project_id=f.project, tenant_id=f.tenant, name="Fresh fork")
            session.add(branch)
            session.commit()
            fresh_branch = branch.id
        with (
            tenant_scope(f.tenant),
            principal_scope(f.principal),
            selected_branch_scope(fresh_branch),
            Session(engine) as session,
        ):
            root = session.get(Entity, ids.source)
            ensure_working_copy(session, root, resource_kind="entity", display_name="Fresh fork")
            session.commit()
        assert _admitted(engine, f, ids, "read"), (
            "A new unreviewed physical view leaves Main on its committed requirement"
        )
        with Session(owner_engine) as session:
            _review_rule_inputs(session, f, stored.id)
            session.commit()
        _run(owner_engine)
        assert _admitted(engine, f, ids, "read")
