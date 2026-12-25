"""Compacting a joined branch changes no access: approvals follow the label."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.assets.edges import AssetEdge
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.permissions.data_access.rule_store import create_rule
from backend.modules.permissions.data_access.rules import (
    FieldPredicate,
    FieldValues,
    GrantRule,
    GrantScope,
    PrincipalSelector,
    RelatedValues,
    RelationshipStep,
)
from backend.tests.integration.access.test_access_rules_engine import (
    _actor,
    _classification,
    _review_rule_inputs,
    _run,
    _visible,
)
from backend.tests.integration.access.test_bundled_relationship_access import (
    Source,
    _signed_by_rule,
)
from backend.tests.integration.branches.test_main_compaction_triggers import _branch, _join_main
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.main_compaction import compact

pytestmark = pytest.mark.integration


@dataclass
class World:
    member: uuid.UUID
    manager: uuid.UUID
    athletes: dict[str, uuid.UUID]
    link: uuid.UUID
    edge: uuid.UUID
    grant: uuid.UUID
    classification: uuid.UUID


def _manages(f) -> GrantRule:
    """Each person sees the athletes the record linked to them manages."""
    return GrantRule(
        selector=PrincipalSelector(source="linked_entity"),
        scopes=(
            GrantScope(
                dimension_id=f.dimension,
                values=RelatedValues(
                    path=(RelationshipStep(relationship_type="manages", direction="outgoing"),),
                    value=FieldValues(path=("properties", "athlete_id")),
                ),
            ),
        ),
    )


def _world(owner_engine, f, *, bundled: uuid.UUID | None = None) -> World:
    """A manager of one of two athletes, all of it written on a branch that joined Main."""
    with Session(owner_engine, expire_on_commit=False) as session:
        project = session.get(Project, f.project)
        branch = _branch(session, project)

        def entity(kind: str, name: str, **properties: str) -> Entity:
            row = Entity(
                project_id=f.project,
                tenant_id=f.tenant,
                project_branch_id=branch.id,
                entity_type=kind,
                canonical_name=name,
                properties=properties,
            )
            session.add(row)
            session.flush()
            return row

        with selected_branch_scope(branch.id):
            manager = entity("staff", "Manager")
            managed = entity("athlete", "Managed", athlete_id="first")
            other = entity("athlete", "Other", athlete_id="second")
            link = EntityRelationship(
                project_id=f.project,
                tenant_id=f.tenant,
                project_branch_id=branch.id,
                from_entity_id=manager.id,
                to_entity_id=managed.id,
                relationship_type="manages",
            )
            edge = AssetEdge(
                tenant_id=f.tenant,
                project_branch_id=branch.id,
                upstream_kind="entity",
                upstream_id=manager.id,
                downstream_kind="entity",
                downstream_id=managed.id,
                edge_type="derived_from",
            )
            session.add_all([link, edge])
            session.flush()
        session.execute(
            text(
                "INSERT INTO access_principal_links(tenant_id,project_id,principal_kind,"
                "principal_id,entity_id) VALUES(:t,:p,'user',:u,:e)"
            ),
            {"t": f.tenant, "p": f.project, "u": f.principal.principal_id, "e": manager.id},
        )
        if bundled is not None:
            Source(session, f).bundle(
                session, managed.id, [(bundled, manager.id)], branch=branch.id
            )
        session.commit()
        _join_main(session, project, branch)
        classification = create_rule(
            session, f.project, _actor(f), name="Athletes", rule=_classification(f)
        )
        grant = create_rule(session, f.project, _actor(f), name="Managers", rule=_manages(f))
        for rule in (classification, grant):
            _review_rule_inputs(session, f, rule.id)
        session.commit()
        world = World(
            member=branch.id,
            manager=manager.id,
            athletes={"managed": managed.id, "other": other.id},
            link=link.id,
            edge=edge.id,
            grant=grant.id,
            classification=classification.id,
        )
    _run(owner_engine)
    return world


def _count(session: Session, statement: str, **params: object) -> int:
    return int(session.execute(text(statement), params).scalar_one())


def _matching(session: Session, kind: str, table: str, target: uuid.UUID) -> int:
    """Approvals of this record that match it as it is now."""
    return _count(
        session,
        "SELECT count(*) FROM lodge_private.access_input_evidence e "
        "JOIN access_input_approvals a ON a.id=e.approval_id "
        f"JOIN {table} r ON r.id=e.target_id WHERE e.target_kind=:kind AND e.target_id=:id "
        "AND e.semantic_digest=lodge_private.access_input_digest(a.rule_definition,:kind,"
        "lodge_private.grant_input_semantic(:kind,to_jsonb(r))"
        "||jsonb_build_object('project_id',e.project_id))",
        kind=kind,
        id=target,
    )


def _compact_as_worker(owner_engine, member: uuid.UUID) -> str:
    """The actor runs in the worker's system scope, on the schema owner's connection."""
    with Session(owner_engine) as session:
        outcome, _progress = compact(session, member)
        session.commit()
    return outcome


def _relabel(session: Session, table: str, target: uuid.UUID, extra: str = "") -> None:
    session.execute(text("SELECT set_config('lodge.main_compaction','on',true)"))
    session.execute(
        text(f"UPDATE {table} SET project_branch_id=NULL{extra} WHERE id=:id"), {"id": target}
    )


def test_compaction_keeps_every_approval_and_everyones_access(engine, owner_engine, access_fixture):
    f = access_fixture
    world = _world(owner_engine, f)
    seen = _visible(engine, f)
    assert "Managed" in seen and "Other" not in seen
    with Session(owner_engine) as session:
        approved = {
            (kind, target): _matching(session, kind, table, target)
            for kind, table, target in (
                ("entity", "entities", world.manager),
                ("entity", "entities", world.athletes["managed"]),
                ("entity", "entities", world.athletes["other"]),
                ("relationship", "entity_relationships", world.link),
            )
        }
    assert all(approved.values()), approved

    assert _compact_as_worker(owner_engine, world.member) == "compacted"

    # Nothing is hidden or queued by the relabel itself.
    assert _visible(engine, f) == seen
    with Session(owner_engine) as session:
        for (kind, target), before in approved.items():
            table = "entities" if kind == "entity" else "entity_relationships"
            assert _matching(session, kind, table, target) == before
        for table in ("entities", "entity_relationships", "asset_edges"):
            assert not _count(
                session, f"SELECT count(*) FROM {table} WHERE project_branch_id=:b", b=world.member
            )
        assert not _count(
            session,
            "SELECT count(*) FROM lodge_private.access_record_holds WHERE project_id=:p",
            p=f.project,
        )
        # Every rule reads the relabelled records again and decides the same.
        for target in (world.manager, *world.athletes.values()):
            session.execute(
                text("SELECT lodge_private.enqueue_record(:t,:p,'entity',CAST(:id AS text))"),
                {"t": f.tenant, "p": f.project, "id": target},
            )
        session.execute(
            text("SELECT lodge_private.enqueue_principal_work(NULL,:p,NULL,NULL)"), {"p": f.project}
        )
        session.commit()
    _run(owner_engine)
    assert _visible(engine, f) == seen


def test_relabel_does_not_approve_what_nobody_confirmed(owner_engine, access_fixture):
    f = access_fixture
    world = _world(owner_engine, f)
    stale, missing = world.athletes["managed"], world.athletes["other"]
    with Session(owner_engine) as session:
        session.execute(
            text(
                "UPDATE lodge_private.access_input_evidence SET semantic_digest='changed since' "
                "WHERE target_id=:id"
            ),
            {"id": stale},
        )
        session.execute(
            text("DELETE FROM lodge_private.access_input_evidence WHERE target_id=:id"),
            {"id": missing},
        )
        session.commit()
    assert _compact_as_worker(owner_engine, world.member) == "compacted"
    with Session(owner_engine) as session:
        assert _matching(session, "entity", "entities", stale) == 0
        assert not _count(
            session,
            "SELECT count(*) FROM lodge_private.access_input_evidence WHERE target_id=:id",
            id=missing,
        )


def test_the_marker_admits_nothing_but_a_pure_relabel(owner_engine, access_fixture):
    f = access_fixture
    world = _world(owner_engine, f)
    target = world.athletes["other"]

    def refused(run) -> None:
        with Session(owner_engine) as session:
            with pytest.raises(DBAPIError) as error:
                run(session)
            assert error.value.orig.pgcode == "42501"
            session.rollback()

    stolen = json.dumps({"athlete_id": "first"})
    refused(lambda s: _relabel(s, "entities", target, f",properties='{stolen}'::jsonb"))
    refused(lambda s: _relabel(s, "entities", target, ",entity_type='staff'"))
    refused(
        lambda s: _relabel(s, "entity_relationships", world.link, f",to_entity_id='{target}'::uuid")
    )

    # One changed row in the statement refuses the whole statement.
    def mixed(session: Session) -> None:
        session.execute(text("SELECT set_config('lodge.main_compaction','on',true)"))
        session.execute(
            text(
                "UPDATE entities SET project_branch_id=NULL,"
                "entity_type=CASE WHEN id=:id THEN 'staff' ELSE entity_type END "
                "WHERE project_branch_id=:b"
            ),
            {"id": target, "b": world.member},
        )

    refused(mixed)


def test_an_open_branchs_records_cannot_be_relabelled_to_main(owner_engine, access_fixture):
    f = access_fixture
    world = _world(owner_engine, f)
    with Session(owner_engine) as session:
        session.execute(
            text("DELETE FROM project_main_members WHERE branch_id=:b"), {"b": world.member}
        )
        session.commit()
    with Session(owner_engine) as session:
        with pytest.raises(DBAPIError) as error:
            _relabel(session, "entity_relationships", world.link)
        assert error.value.orig.pgcode == "42501"
        session.rollback()


def test_a_rule_that_names_the_branch_still_reads_the_label(owner_engine, access_fixture):
    f = access_fixture
    world = _world(owner_engine, f)
    named = _classification(f)
    condition = FieldPredicate(
        path=("project_branch_id",), operator="in", values=(str(world.member),)
    )
    with Session(owner_engine) as session:
        rule = create_rule(
            session,
            f.project,
            _actor(f),
            name="Branch",
            rule=named.model_copy(
                update={"selector": named.selector.model_copy(update={"conditions": (condition,)})}
            ),
        )
        _review_rule_inputs(session, f, rule.id)
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        with pytest.raises(DBAPIError) as error:
            _relabel(session, "entities", world.athletes["other"])
        assert error.value.orig.pgcode == "42501"
        session.rollback()


def test_lineage_approvals_follow_the_label(owner_engine, access_fixture):
    f = access_fixture
    world = _world(owner_engine, f)
    lineage = GrantRule(
        selector=PrincipalSelector(source="linked_entity"),
        scopes=(
            GrantScope(
                dimension_id=f.dimension,
                values=RelatedValues(
                    path=(
                        RelationshipStep(
                            relationship_type="derived_from",
                            direction="outgoing",
                            domain="lineage",
                        ),
                    ),
                    value=FieldValues(path=("properties", "athlete_id")),
                ),
            ),
        ),
    )
    with Session(owner_engine) as session:
        rule = create_rule(session, f.project, _actor(f), name="Lineage", rule=lineage)
        _review_rule_inputs(session, f, rule.id)
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        before = _matching(session, "asset_edge", "asset_edges", world.edge)
    assert before == 1
    assert _compact_as_worker(owner_engine, world.member) == "compacted"
    with Session(owner_engine) as session:
        assert _matching(session, "asset_edge", "asset_edges", world.edge) == before
        assert session.get(ProjectBranch, world.member) is not None


def test_bundled_relationship_approvals_follow_the_label(owner_engine, access_fixture):
    f = access_fixture
    bundled = uuid.uuid4()
    world = _world(owner_engine, f, bundled=bundled)
    with Session(owner_engine) as session:
        rule = create_rule(
            session,
            f.project,
            _actor(f),
            name="Signed",
            rule=_classification(f).model_copy(
                update={"scopes": _signed_by_rule(f).scopes},
            ),
        )
        session.commit()
        approval = _review_rule_inputs(session, f, rule.id)
        session.commit()
    _run(owner_engine)

    matching = text(
        "SELECT count(*) FROM lodge_private.access_input_evidence e "
        "JOIN access_input_approvals a ON a.id=e.approval_id "
        "CROSS JOIN LATERAL (SELECT jsonb_build_object('id',o.id,'project_id',b.project_id,"
        "'tenant_id',b.tenant_id,'project_branch_id',b.project_branch_id,"
        "'from_entity_id',b.source_entity_id,'to_entity_id',o.target,"
        "'relationship_type','signed_by','properties','{}'::jsonb) AS row "
        "FROM tabular_relationship_bundles b CROSS JOIN LATERAL "
        "unnest(b.relationship_ids,b.target_entity_ids) o(id,target) WHERE o.id=:id) r "
        "WHERE e.target_kind='relationship' AND e.target_id=:id AND e.approval_id=:approval "
        "AND e.semantic_digest=lodge_private.access_input_digest("
        "a.rule_definition,'relationship',r.row)"
    )
    params = {"id": bundled, "approval": approval}
    with Session(owner_engine) as session:
        assert session.execute(matching, params).scalar_one() == 1
        session.execute(text("SELECT set_config('lodge.main_compaction','on',true)"))
        session.execute(
            text(
                "UPDATE tabular_relationship_bundles SET project_branch_id=NULL,"
                "branch_scope_id='00000000-0000-0000-0000-000000000000' "
                "WHERE project_branch_id=:b"
            ),
            {"b": world.member},
        )
        assert session.execute(matching, params).scalar_one() == 1
        assert not _count(
            session,
            "SELECT count(*) FROM lodge_private.access_record_holds WHERE target_id=:id",
            id=bundled,
        )
        session.commit()


def test_a_change_list_is_deleted_only_after_its_records_moved(owner_engine, access_fixture):
    f = access_fixture
    world = _world(owner_engine, f)
    delete = text("DELETE FROM project_branch_changes WHERE resource_id=:id")
    with Session(owner_engine) as session:
        with pytest.raises(DBAPIError) as error:
            session.execute(delete, {"id": world.link})
        assert error.value.orig.pgcode == "42501"
        session.rollback()
        _relabel(session, "entity_relationships", world.link)
        assert session.execute(delete, {"id": world.link}).rowcount == 1
        session.rollback()
