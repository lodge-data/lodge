"""A branch mapping can be approved as a rule input source, on that branch only.

Admins iterate on new data in a project branch, and branch records are judged
by Main's live rules. A mapping on a branch that writes a rule's inputs must be
approvable the way a Main mapping is, or its runs can never write those inputs.
These tests pin that the approval admits only a live, leased run of the exact
approved mapping on its own branch, that a hold on a branch record it produced
is released by that approval, and that a merge ends it: Main needs a new one.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.tabular_mapping.materialization.entities import (
    persist_new_tabular_entities,
)
from backend.modules.ontology.tabular_mapping.materialization.input_writes import (
    MaterializationInputBinding,
    _installed_binding,
)
from backend.modules.permissions.data_access.input_approvals import approve_mapping_inputs
from backend.modules.permissions.data_access.rule_store import get_rule
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.tests.integration.access.test_access_change_inputs import (
    COACH_RULE,
    _approvals,
    _roster_mapping,
    _rule_id,
)
from backend.tests.integration.access.test_access_change_sets import (
    _as_person,
    _decide,
    _draft,
    _operations,
    _preview,
    _run,
)
from backend.tests.integration.access.test_access_change_sets import (
    world as world,
)
from backend.tests.integration.access.test_access_classification_admission import _field_rule, _grant
from backend.tests.integration.access.test_access_mapping_approval_syncs import _admitted, _next_sync
from backend.tests.integration.access.test_access_rules_engine import _actor, _visible
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration


def _branch(owner_engine, f: AccessFixture, name: str = "Slack trial") -> uuid.UUID:
    with Session(owner_engine) as session:
        branch = ProjectBranch(project_id=f.project, tenant_id=f.tenant, name=name, status="active")
        session.add(branch)
        session.commit()
        return branch.id


def _move_to_branch(owner_engine, mapping_id: uuid.UUID, branch_id: uuid.UUID) -> None:
    """Make the roster mapping a branch mapping, as one created on that branch is."""
    with Session(owner_engine) as session:
        session.execute(
            text("UPDATE tabular_ontology_mappings SET project_branch_id=:b WHERE id=:m"),
            {"b": branch_id, "m": mapping_id},
        )
        session.commit()


def _coach_rule(engine, owner_engine, f: AccessFixture, ids: dict) -> uuid.UUID:
    """The coach grant, approved through a change set while no Main mapping feeds it."""
    change_id, _ = _draft(engine, f, _operations(f, ids, uuid.uuid4()))
    _preview(owner_engine, f, change_id)
    _decide(engine, owner_engine, f, change_id, "approve")
    return _rule_id(owner_engine, f, COACH_RULE)


def _approve_source(
    engine,
    owner_engine,
    f: AccessFixture,
    rule_id: uuid.UUID,
    mapping_id: uuid.UUID,
    materialization_id: uuid.UUID,
) -> uuid.UUID:
    """An admin approves one mapping revision as the rule's source, as the API does."""
    with _as_person(engine, f) as session:
        approval = approve_mapping_inputs(
            session,
            f.project,
            _actor(f),
            get_rule(session, f.project, rule_id),
            mapping_id,
            materialization_id,
        )
        session.commit()
    _run(owner_engine)
    return approval


def _completed(owner_engine, rule_id: uuid.UUID, approval_id: uuid.UUID) -> bool:
    [row] = [a for a in _approvals(owner_engine, rule_id) if a["id"] == approval_id]
    return row["completed_at"] is not None and row["revoked_at"] is None


def test_an_approved_branch_mapping_admits_only_its_runs_on_its_branch(owner_engine, world):
    f, ids, engine = world
    rule_id = _coach_rule(engine, owner_engine, f, ids)
    branch = _branch(owner_engine, f)
    mapping_id, _ = _roster_mapping(owner_engine, f)
    _move_to_branch(owner_engine, mapping_id, branch)
    reviewed, _ = _next_sync(owner_engine, f, mapping_id, branch)

    approval = _approve_source(engine, owner_engine, f, rule_id, mapping_id, reviewed)
    materialization, run = _next_sync(owner_engine, f, mapping_id, branch)
    on_branch = _admitted(owner_engine, f, mapping_id, rule_id, materialization, run)
    branch_row = _admitted(
        owner_engine,
        f,
        mapping_id,
        rule_id,
        materialization,
        run,
        row_fields={"project_branch_id": str(branch)},
    )
    main_row = _admitted(
        owner_engine,
        f,
        mapping_id,
        rule_id,
        materialization,
        run,
        row_fields={"project_branch_id": None},
    )
    main_materialization, main_run = _next_sync(owner_engine, f, mapping_id, None)
    on_main = _admitted(owner_engine, f, mapping_id, rule_id, main_materialization, main_run)

    assert _completed(owner_engine, rule_id, approval)
    assert on_branch["admission"] == (approval,)
    assert on_branch["guard"] == approval
    assert approval in on_branch["current"]
    assert branch_row["guard"] == approval
    # The approved branch run still cannot write a Main row.
    assert main_row["guard"] is None
    # The same mapping run outside its branch is not what was approved.
    assert on_main["admission"] == ()
    assert on_main["guard"] is None


def test_an_unapproved_or_changed_branch_mapping_is_refused(owner_engine, world):
    f, ids, engine = world
    rule_id = _coach_rule(engine, owner_engine, f, ids)
    branch = _branch(owner_engine, f)
    mapping_id, _ = _roster_mapping(owner_engine, f)
    _move_to_branch(owner_engine, mapping_id, branch)

    materialization, run = _next_sync(owner_engine, f, mapping_id, branch)
    unapproved = _admitted(owner_engine, f, mapping_id, rule_id, materialization, run)
    approval = _approve_source(engine, owner_engine, f, rule_id, mapping_id, materialization)
    with Session(owner_engine) as session:
        session.execute(
            text(
                "UPDATE tabular_ontology_mappings SET mapping_config=jsonb_set(mapping_config,"
                "'{relationship_mappings,0,source_column}','\"assistant_id\"') WHERE id=:m"
            ),
            {"m": mapping_id},
        )
        session.commit()
    materialization, run = _next_sync(owner_engine, f, mapping_id, branch)
    changed = _admitted(owner_engine, f, mapping_id, rule_id, materialization, run)

    assert unapproved["admission"] == () and unapproved["guard"] is None
    assert changed["admission"] == () and changed["guard"] is None
    assert approval not in changed["current"]


@pytest.mark.parametrize("approved", [False, True], ids=["unapproved", "approved"])
def test_branch_materialization_writes_ledger_with_its_exact_approval(
    owner_engine, world, approved
):
    f, ids, engine = world
    rule_id = _coach_rule(engine, owner_engine, f, ids)
    branch_id = _branch(owner_engine, f)
    mapping_id, _ = _roster_mapping(owner_engine, f)
    _move_to_branch(owner_engine, mapping_id, branch_id)
    materialization_id, run_id = _next_sync(owner_engine, f, mapping_id, branch_id)
    if approved:
        _approve_source(engine, owner_engine, f, rule_id, mapping_id, materialization_id)

    with Session(owner_engine) as session:
        main = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="person",
            canonical_name="Main person",
            properties={},
        )
        session.add(main)
        session.commit()
        main_id = main.id

    with project_branch_scope(branch_id), Session(owner_engine) as session:
        run = session.get(TabularOntologyMaterializationRun, run_id)
        binding = MaterializationInputBinding(
            run.id,
            f.project,
            f.tenant,
            branch_id,
            mapping_id,
            run.datatable_id,
            run.source_transaction_id,
            run.actor_id,
            run.lease_token,
            materialization_id,
        )
        main = session.get(Entity, main_id)
        if not approved:
            with _installed_binding(session, binding), pytest.raises(DBAPIError) as error:
                ensure_working_copy(
                    session, main, resource_kind="entity", display_name=main.canonical_name
                )
            assert error.value.orig.pgcode == "42501"
            session.rollback()
            return

        with _installed_binding(session, binding):
            fork = ensure_working_copy(
                session, main, resource_kind="entity", display_name=main.canonical_name
            )
            imported = Entity(
                project_id=f.project,
                tenant_id=f.tenant,
                project_branch_id=branch_id,
                entity_type="person",
                canonical_name="Imported person",
                properties={},
            )
            assert persist_new_tabular_entities(session, entities=[imported]) == 1
        ledger = dict(
            session.execute(
                text(
                    "SELECT resource_id, logical_resource_id FROM project_branch_changes "
                    "WHERE branch_id=:branch AND resource_id IN (:fork,:imported)"
                ),
                {"branch": branch_id, "fork": fork.id, "imported": imported.id},
            ).all()
        )
        assert ledger == {fork.id: main_id, imported.id: imported.id}
        session.commit()


def test_another_branch_cannot_use_a_branch_mapping_approval(owner_engine, world):
    f, ids, engine = world
    rule_id = _coach_rule(engine, owner_engine, f, ids)
    branch, other = _branch(owner_engine, f), _branch(owner_engine, f, "Dropbox trial")
    mapping_id, _ = _roster_mapping(owner_engine, f)
    _move_to_branch(owner_engine, mapping_id, branch)
    reviewed, _ = _next_sync(owner_engine, f, mapping_id, branch)
    _approve_source(engine, owner_engine, f, rule_id, mapping_id, reviewed)

    materialization, run = _next_sync(owner_engine, f, mapping_id, other)
    result = _admitted(owner_engine, f, mapping_id, rule_id, materialization, run)

    assert result["admission"] == ()
    assert result["guard"] is None


def test_merging_the_branch_requires_a_new_approval_on_main(owner_engine, world):
    f, ids, engine = world
    rule_id = _coach_rule(engine, owner_engine, f, ids)
    branch = _branch(owner_engine, f)
    mapping_id, _ = _roster_mapping(owner_engine, f)
    _move_to_branch(owner_engine, mapping_id, branch)
    reviewed, _ = _next_sync(owner_engine, f, mapping_id, branch)
    branch_approval = _approve_source(engine, owner_engine, f, rule_id, mapping_id, reviewed)
    # A merge promotes a mapping created on the branch by relabelling it onto Main.
    with Session(owner_engine) as session:
        session.execute(
            text(
                "UPDATE tabular_ontology_mappings SET project_branch_id=NULL,updated_at=now() "
                "WHERE id=:m"
            ),
            {"m": mapping_id},
        )
        session.execute(
            text("UPDATE project_branches SET status='merged',merged_at=now() WHERE id=:b"),
            {"b": branch},
        )
        session.commit()

    materialization, run = _next_sync(owner_engine, f, mapping_id, None)
    after_merge = _admitted(owner_engine, f, mapping_id, rule_id, materialization, run)
    main_approval = _approve_source(engine, owner_engine, f, rule_id, mapping_id, materialization)
    materialization, run = _next_sync(owner_engine, f, mapping_id, None)
    reapproved = _admitted(owner_engine, f, mapping_id, rule_id, materialization, run)

    assert after_merge["admission"] == () and after_merge["guard"] is None
    assert branch_approval not in after_merge["current"]
    assert reapproved["admission"] == (main_approval,)
    assert reapproved["guard"] == main_approval


def test_a_closed_branch_ends_its_mapping_approval_and_refuses_new_ones(owner_engine, world):
    f, ids, engine = world
    rule_id = _coach_rule(engine, owner_engine, f, ids)
    branch = _branch(owner_engine, f)
    mapping_id, _ = _roster_mapping(owner_engine, f)
    _move_to_branch(owner_engine, mapping_id, branch)
    reviewed, _ = _next_sync(owner_engine, f, mapping_id, branch)
    approval = _approve_source(engine, owner_engine, f, rule_id, mapping_id, reviewed)
    materialization, run = _next_sync(owner_engine, f, mapping_id, branch)
    with Session(owner_engine) as session:
        session.execute(
            text("UPDATE project_branches SET status='archived',archived_at=now() WHERE id=:b"),
            {"b": branch},
        )
        session.commit()

    closed = _admitted(owner_engine, f, mapping_id, rule_id, materialization, run)
    with pytest.raises(Exception, match="Choose an active mapping"):
        _approve_source(engine, owner_engine, f, rule_id, mapping_id, materialization)

    assert closed["admission"] == () and closed["guard"] is None
    assert approval not in closed["current"]


def test_approving_a_branch_mapping_releases_the_hold_on_its_branch_records(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    branch = _branch(owner_engine, f)
    mapping_id, _ = _roster_mapping(owner_engine, f)
    _move_to_branch(owner_engine, mapping_id, branch)
    reviewed, _ = _next_sync(owner_engine, f, mapping_id, branch)
    with project_branch_scope(branch), Session(owner_engine) as session:
        session.add(
            Entity(
                project_id=f.project,
                tenant_id=f.tenant,
                project_branch_id=branch,
                entity_type="person",
                canonical_name="Branch Person",
                properties={"team": "first"},
                source_mapping_id=mapping_id,
                source_materialization_id=reviewed,
            )
        )
        session.commit()
    with Session(owner_engine) as session:
        # The approver holds full authority over the dimension, as an access admin would.
        session.execute(
            text(
                "INSERT INTO access_key_authorities(tenant_id,project_id,dimension_id,"
                "holder_kind,holder_id,may_grant,may_assign,may_remove) "
                "VALUES (:t,:p,:d,'user',:u,true,true,true)"
            ),
            {"t": f.tenant, "p": f.project, "d": f.dimension, "u": f.principal.principal_id},
        )
        rule = _field_rule(session, f)
        _grant(session, f, f.first)
        session.commit()
    _run(owner_engine)
    held = _visible(engine, f)

    approval = _approve_source(engine, owner_engine, f, rule.id, mapping_id, reviewed)

    assert held == set(), "an unreviewed branch record stays held"
    assert _completed(owner_engine, rule.id, approval)
    assert _visible(engine, f) == {"Branch Person"}
