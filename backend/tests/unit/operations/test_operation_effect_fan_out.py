"""One effect acts on every record a list or a relationship names, minus exclusions."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlmodel import Session, select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    STRATUM_WORLD,
    EntityTypeDefinition,
)
from backend.models.knowledge.relationship_type_definitions import (
    CARDINALITY_MANY_TO_ONE,
    RelationshipTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    OperationValidationError,
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.ontology.operations.effects_refs import MAX_REF_ENTITIES
from backend.modules.ontology.operations.object_state import current_state_for_entity

pytestmark = pytest.mark.unit

_STATES = {
    "enabled": True,
    "initial_state": "pending",
    "states": [
        {"name": "pending", "display_name": "Pending"},
        {"name": "approved", "display_name": "Approved"},
        {"name": "rejected", "display_name": "Rejected"},
    ],
}


def _types(session: Session, project: Project) -> None:
    def entity_type(name: str, stratum: str) -> EntityTypeDefinition:
        return EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=name,
            display_name=name.replace("_", " ").title(),
            stratum=stratum,
            operational_config=_STATES if stratum == STRATUM_OPERATIONAL else {},
        )

    def relationship_type(name: str, from_type: str, to_type: str) -> RelationshipTypeDefinition:
        return RelationshipTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=name,
            display_name=name.replace("_", " ").title(),
            from_entity_type=from_type,
            to_entity_type=to_type,
            cardinality=CARDINALITY_MANY_TO_ONE,
            properties=[],
        )

    session.add_all(
        [
            entity_type("escalation", STRATUM_OPERATIONAL),
            entity_type("request", STRATUM_OPERATIONAL),
            entity_type("bid", STRATUM_OPERATIONAL),
            entity_type("job", STRATUM_WORLD),
            entity_type("person", STRATUM_WORLD),
            relationship_type("escalation_holds", "escalation", "job"),
            relationship_type("escalated_to", "escalation", "person"),
            relationship_type("has_bid", "request", "bid"),
        ]
    )
    session.commit()


def _entity(session: Session, project: Project, entity_type: str, name: str) -> Entity:
    row = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        properties={},
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def _operation(
    session: Session,
    project: Project,
    admin_user,
    *,
    target: str,
    effects: list[dict[str, Any]],
    parameters: dict[str, Any],
    name: str = "act",
):
    return create_operation_type(
        session,
        project=project,
        name=name,
        display_name=name.title(),
        target_entity_type=target,
        parameter_schema={"type": "object", "properties": parameters},
        allowed_source_states=[],
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        effect_schema={"version": 1, "effects": effects},
        actor_id=admin_user.id,
    )


def _execute(session: Session, operation_type, target: Entity, admin_user, parameters):
    run = create_operation_run(
        session,
        operation_type=operation_type,
        target_entity=target,
        parameters=parameters,
        actor_id=admin_user.id,
        proposed_by_kind="managed_pipeline",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    execute_operation_run(
        session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    session.commit()
    session.refresh(run)
    return run


def _links(session: Session, relationship_type: str) -> set[tuple[uuid.UUID, uuid.UUID]]:
    return {
        (row.from_entity_id, row.to_entity_id)
        for row in session.exec(
            select(EntityRelationship).where(
                EntityRelationship.relationship_type == relationship_type
            )
        ).all()
    }


_LINK_HELD_JOBS = {
    "kind": "create_relationship",
    "relationship_type": "escalation_holds",
    "from_ref": "target",
    "to_ref": "param_all:job_ids",
}
_JOB_IDS = {"job_ids": {"type": "array", "items": {"type": "string"}}}


def test_one_effect_links_the_target_to_every_listed_record(
    db_session: Session, project: Project, admin_user
) -> None:
    _types(db_session, project)
    escalation = _entity(db_session, project, "escalation", "Late steel")
    jobs = [_entity(db_session, project, "job", f"Job {index}") for index in range(80)]
    operation = _operation(
        db_session,
        project,
        admin_user,
        target="escalation",
        effects=[_LINK_HELD_JOBS],
        parameters=_JOB_IDS,
    )

    run = _execute(
        db_session, operation, escalation, admin_user, {"job_ids": [str(job.id) for job in jobs]}
    )

    assert run.status == "succeeded"
    assert _links(db_session, "escalation_holds") == {(escalation.id, job.id) for job in jobs}
    (applied,) = run.result["graph_effects"]["applied"]
    assert applied["kind"] == "create_relationship"
    assert len(applied["relationships"]) == 80

    # A rerun with an overlapping list adds only the new link.
    extra = _entity(db_session, project, "job", "Job 80")
    _execute(
        db_session,
        operation,
        escalation,
        admin_user,
        {"job_ids": [str(jobs[0].id), str(extra.id), str(jobs[0].id)]},
    )
    assert len(_links(db_session, "escalation_holds")) == 81


def test_a_type_with_discriminators_keeps_one_link_per_value(
    db_session: Session, project: Project, admin_user
) -> None:
    """Passing the same record to the same person twice is two facts, not one."""
    _types(db_session, project)
    passed = db_session.exec(
        select(RelationshipTypeDefinition).where(RelationshipTypeDefinition.name == "escalated_to")
    ).one()
    passed.properties = [{"name": name, "type": "string"} for name in ("update_id", "note")]
    passed.qualifier_discriminators = ["update_id"]
    db_session.add(passed)
    db_session.commit()
    escalation = _entity(db_session, project, "escalation", "Late steel")
    people = [_entity(db_session, project, "person", name) for name in ("Ana", "Ben")]
    operation = _operation(
        db_session,
        project,
        admin_user,
        target="escalation",
        effects=[
            {
                "kind": "create_relationship",
                "relationship_type": "escalated_to",
                "from_ref": "target",
                "to_ref": "param_all:people",
                "properties": {"update_id": {"run": "id"}, "note": {"parameter": "note"}},
            }
        ],
        parameters={
            "people": {"type": "array", "items": {"type": "string"}},
            "note": {"type": "string"},
        },
    )
    ana, ben = (str(person.id) for person in people)

    first = _execute(
        db_session, operation, escalation, admin_user, {"people": [ana, ben, ana], "note": "One"}
    )
    _execute(db_session, operation, escalation, admin_user, {"people": [ana], "note": "Two"})

    rows = db_session.exec(
        select(EntityRelationship).where(EntityRelationship.relationship_type == "escalated_to")
    ).all()
    assert sorted((str(row.to_entity_id), row.properties["note"]) for row in rows) == sorted(
        [(ana, "One"), (ben, "One"), (ana, "Two")]
    )
    (applied,) = first.result["graph_effects"]["applied"]
    assert len({link["relationship_id"] for link in applied["relationships"]}) == 2


def test_an_empty_list_links_nothing(db_session: Session, project: Project, admin_user) -> None:
    _types(db_session, project)
    escalation = _entity(db_session, project, "escalation", "Quiet")
    operation = _operation(
        db_session,
        project,
        admin_user,
        target="escalation",
        effects=[_LINK_HELD_JOBS],
        parameters=_JOB_IDS,
    )

    run = _execute(db_session, operation, escalation, admin_user, {"job_ids": []})

    assert run.status == "succeeded"
    assert run.result["graph_effects"]["applied"][0]["relationships"] == []


def test_one_unknown_id_fails_the_run_before_any_link(
    db_session: Session, project: Project, admin_user
) -> None:
    _types(db_session, project)
    escalation = _entity(db_session, project, "escalation", "Late steel")
    job = _entity(db_session, project, "job", "Job 1")
    operation = _operation(
        db_session,
        project,
        admin_user,
        target="escalation",
        effects=[_LINK_HELD_JOBS],
        parameters=_JOB_IDS,
    )

    with pytest.raises(OperationValidationError, match="item 1 was not found"):
        _execute(
            db_session,
            operation,
            escalation,
            admin_user,
            {"job_ids": [str(job.id), str(uuid.uuid4())]},
        )
    db_session.rollback()
    assert _links(db_session, "escalation_holds") == set()


def test_an_id_from_another_project_reads_as_not_found(
    db_session: Session, project: Project, admin_user
) -> None:
    """A caller-supplied id never confirms a record exists outside the run's project."""
    _types(db_session, project)
    escalation = _entity(db_session, project, "escalation", "Late steel")
    other = Project(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        name="Other project",
        owner_id=admin_user.id,
    )
    db_session.add(other)
    db_session.commit()
    foreign_job = _entity(db_session, other, "job", "Someone else's job")
    operation = _operation(
        db_session,
        project,
        admin_user,
        target="escalation",
        effects=[_LINK_HELD_JOBS],
        parameters=_JOB_IDS,
    )

    with pytest.raises(OperationValidationError, match="item 0 was not found"):
        _execute(db_session, operation, escalation, admin_user, {"job_ids": [str(foreign_job.id)]})
    db_session.rollback()
    assert _links(db_session, "escalation_holds") == set()


def test_a_list_over_the_limit_is_refused(
    db_session: Session, project: Project, admin_user
) -> None:
    _types(db_session, project)
    escalation = _entity(db_session, project, "escalation", "Huge")
    operation = _operation(
        db_session,
        project,
        admin_user,
        target="escalation",
        effects=[_LINK_HELD_JOBS],
        parameters=_JOB_IDS,
    )

    with pytest.raises(OperationValidationError, match=f"at most {MAX_REF_ENTITIES}"):
        _execute(
            db_session,
            operation,
            escalation,
            admin_user,
            {"job_ids": [str(uuid.uuid4()) for _ in range(MAX_REF_ENTITIES + 1)]},
        )


def test_approve_one_bid_and_reject_the_rest(
    db_session: Session, project: Project, admin_user
) -> None:
    _types(db_session, project)
    request = _entity(db_session, project, "request", "Steel order")
    bids = [_entity(db_session, project, "bid", f"Bid {index}") for index in range(3)]
    operation = _operation(
        db_session,
        project,
        admin_user,
        target="request",
        effects=[
            {
                "kind": "create_relationship",
                "relationship_type": "has_bid",
                "from_ref": "target",
                "to_ref": "param_all:bid_ids",
            }
        ],
        parameters={"bid_ids": {"type": "array"}},
        name="add_bids",
    )
    _execute(db_session, operation, request, admin_user, {"bid_ids": [str(b.id) for b in bids]})
    award = _operation(
        db_session,
        project,
        admin_user,
        target="request",
        effects=[
            {"kind": "update_entity_state", "entity_ref": "param:winner", "state": "approved"},
            {
                "kind": "update_entity_state",
                "entity_ref": "linked_all:has_bid",
                "exclude_refs": ["param:winner"],
                "state": "rejected",
            },
        ],
        parameters={"winner": {"type": "string"}},
        name="award",
    )

    run = _execute(db_session, award, request, admin_user, {"winner": str(bids[1].id)})

    assert run.status == "succeeded"
    states = [current_state_for_entity(db_session, bid) for bid in bids]
    assert states == ["rejected", "approved", "rejected"]
    rejected = run.result["graph_effects"]["applied"][1]["entities"]
    assert {entry["entity_id"] for entry in rejected} == {str(bids[0].id), str(bids[2].id)}


def test_one_effect_unlinks_every_listed_record_and_skips_links_already_gone(
    db_session: Session, project: Project, admin_user
) -> None:
    _types(db_session, project)
    escalation = _entity(db_session, project, "escalation", "Late steel")
    jobs = [_entity(db_session, project, "job", f"Job {index}") for index in range(3)]
    link = _operation(
        db_session,
        project,
        admin_user,
        target="escalation",
        effects=[_LINK_HELD_JOBS],
        parameters=_JOB_IDS,
        name="hold",
    )
    _execute(db_session, link, escalation, admin_user, {"job_ids": [str(jobs[0].id)]})
    release = _operation(
        db_session,
        project,
        admin_user,
        target="escalation",
        effects=[{**_LINK_HELD_JOBS, "kind": "delete_relationship"}],
        parameters=_JOB_IDS,
        name="release",
    )

    run = _execute(
        db_session, release, escalation, admin_user, {"job_ids": [str(job.id) for job in jobs]}
    )

    assert run.status == "succeeded"
    assert _links(db_session, "escalation_holds") == set()
    assert len(run.result["graph_effects"]["applied"][0]["relationships"]) == 1


def test_an_action_links_its_target_to_a_person(
    db_session: Session, project: Project, admin_user
) -> None:
    _types(db_session, project)
    escalation = _entity(db_session, project, "escalation", "Late steel")
    person = _entity(db_session, project, "person", "Dana Planner")
    operation = _operation(
        db_session,
        project,
        admin_user,
        target="escalation",
        effects=[
            {
                "kind": "create_relationship",
                "relationship_type": "escalated_to",
                "from_ref": "target",
                "to_ref": "param:owner",
            }
        ],
        parameters={"owner": {"type": "string"}},
    )

    _execute(db_session, operation, escalation, admin_user, {"owner": str(person.id)})

    assert _links(db_session, "escalated_to") == {(escalation.id, person.id)}


@pytest.mark.parametrize(
    ("effect", "parameters", "message"),
    [
        (
            {"kind": "link_records"},
            {},
            "is not an effect kind; use one of",
        ),
        (
            {**_LINK_HELD_JOBS, "from_ref": "linked_all:escalation_holds"},
            _JOB_IDS,
            "on both from_ref and to_ref",
        ),
        (
            {**_LINK_HELD_JOBS, "to_ref": "param:job_id", "exclude_refs": ["param:other"]},
            {"job_id": {"type": "string"}},
            "exclude_refs needs a ref that names several records",
        ),
        (_LINK_HELD_JOBS, {}, "which parameter_schema does not declare"),
        (_LINK_HELD_JOBS, {"job_ids": {"type": "string"}}, '"type": "array"'),
        (
            {
                "kind": "swap_entity_properties",
                "entity_ref": "param_all:job_ids",
                "properties": ["a"],
            },
            _JOB_IDS,
            "names several records, and this field takes one",
        ),
        (
            {**_LINK_HELD_JOBS, "to_ref": "jobs:all"},
            _JOB_IDS,
            "is not available; use target, entity:<id>",
        ),
        (
            {**_LINK_HELD_JOBS, "unknown": 1},
            _JOB_IDS,
            "a create_relationship effect takes",
        ),
    ],
)
def test_definitions_that_cannot_work_are_refused_with_the_fix(
    db_session: Session, project: Project, admin_user, effect, parameters, message
) -> None:
    _types(db_session, project)

    with pytest.raises(OperationValidationError, match=message):
        _operation(
            db_session,
            project,
            admin_user,
            target="escalation",
            effects=[effect],
            parameters=parameters,
        )


def test_a_list_on_a_branch_reads_each_record_as_the_branch_sees_it(
    db_session: Session, project: Project
) -> None:
    """A listed record changed on the branch resolves to its working copy, the rest to Main."""
    from datetime import datetime, timezone

    from backend.core.ontology.branch_scope import (
        selected_branch_scope,
        visible_scoped_rows_by_id,
    )
    from backend.models.project_branches import ProjectBranch
    from backend.modules.ontology.operations.object_state import ensure_branch_entity

    _types(db_session, project)
    changed = _entity(db_session, project, "job", "Changed on the branch")
    untouched = _entity(db_session, project, "job", "Only on Main")
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"branch-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.commit()
    missing = uuid.uuid4()

    with selected_branch_scope(branch.id):
        copy = ensure_branch_entity(db_session, changed)
        db_session.flush()
        assert copy.id != changed.id
        found = visible_scoped_rows_by_id(
            db_session, Entity, [changed.id, untouched.id, missing, changed.id]
        )

    assert set(found) == {changed.id, untouched.id}
    assert found[changed.id].id == copy.id
    assert found[untouched.id].id == untouched.id
    on_main = visible_scoped_rows_by_id(db_session, Entity, [changed.id, untouched.id])
    assert {row.id for row in on_main.values()} == {changed.id, untouched.id}


def test_a_relationship_over_the_limit_is_refused_without_loading_it(
    db_session: Session, project: Project, admin_user
) -> None:
    _types(db_session, project)
    request = _entity(db_session, project, "request", "Huge order")
    bids = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="bid",
            canonical_name=f"Bid {index}",
            properties={},
        )
        for index in range(MAX_REF_ENTITIES + 1)
    ]
    db_session.add_all(bids)
    db_session.flush()
    db_session.add_all(
        [
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=request.id,
                to_entity_id=bid.id,
                relationship_type="has_bid",
                properties={},
            )
            for bid in bids
        ]
    )
    db_session.commit()
    reject_all = _operation(
        db_session,
        project,
        admin_user,
        target="request",
        effects=[
            {"kind": "update_entity_state", "entity_ref": "linked_all:has_bid", "state": "rejected"}
        ],
        parameters={},
        name="reject_all",
    )

    with pytest.raises(OperationValidationError, match=f"at most {MAX_REF_ENTITIES}"):
        _execute(db_session, reject_all, request, admin_user, {})
