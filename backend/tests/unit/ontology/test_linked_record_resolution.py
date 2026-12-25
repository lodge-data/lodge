"""Records of one operational type that link to the same thing become one record.

Two sheets spell an athlete differently, so nothing on the two athlete records
agrees, but both link to the same person. A ``related_entity`` key pairs them.
These tests cover what counts as the same link, which runs that starts by
itself, and that an unchanged set of groups never starts a second one.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_COMPLETED,
    RESOLUTION_RUN_FAILED,
    EntityResolutionCandidate,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.knowledge.relationship_type_definitions import (
    CARDINALITY_MANY_TO_MANY,
    RelationshipTypeDefinition,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.composite_keys.composite_key_groups import (
    composite_key_groups,
)
from backend.modules.ontology.identity_resolution.contract_admin import (
    create_resolution_contract,
)
from backend.modules.ontology.identity_resolution.runs import automatic_run_promotion
from backend.modules.ontology.identity_resolution.runs.automatic_run_promotion import (
    promote_after_materialization,
    promote_after_resolution_run,
)
from backend.modules.ontology.identity_resolution.runs.automatic_runs import (
    SKIP_OPERATIONAL_TYPE,
    request_resolution_after_materialization,
)
from backend.modules.ontology.identity_resolution.runs.linked_record_requests import (
    LINKED_RECORDS_TRIGGER,
)
from backend.modules.ontology.identity_resolution.runs.policy_change_requests import (
    request_runs_for_policy_changes,
)
from backend.modules.ontology.identity_resolution.runs.run_dispatch import (
    execute_queued_resolution_run,
)
from backend.modules.ontology.identity_resolution.types import (
    InvalidResolutionContractError,
    normalize_composite_key_config,
)

pytestmark = pytest.mark.unit

RECORD = "athlete_record"
LINK = "athlete_record_for"
SAME_PERSON_SAME_SPORT = {
    "name": "same_person_same_sport",
    "role": "entity_unique",
    "scope": "project",
    "components": [
        {"kind": "related_entity", "relationship_type": LINK},
        {"kind": "property", "path": ["sport"]},
    ],
    "source": {},
}


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[uuid.UUID]:
    runs: list[uuid.UUID] = []
    monkeypatch.setattr(
        automatic_run_promotion,
        "dispatch_resolution_run",
        lambda run_id, *, project_branch_id: runs.append(run_id),
    )
    return runs


def _athlete_ontology(session: Session, project: Project) -> None:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=RECORD,
            display_name="Athlete record",
            stratum="operational",
            properties=[],
        )
    )
    session.add(
        RelationshipTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=LINK,
            display_name="Athlete record for",
            from_entity_type=RECORD,
            to_entity_type="person",
            cardinality=CARDINALITY_MANY_TO_MANY,
        )
    )
    session.commit()


def _contract(
    session: Session,
    project: Project,
    *,
    entity_type: str = RECORD,
    keys: list[dict[str, Any]] | None = None,
    version: int = 1,
) -> EntityResolutionContract:
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=entity_type,
        version=version,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
        composite_key_config={"keys": keys} if keys else {},
        activation_gate_config={
            "enabled": True,
            "source_definition_required": False,
            "fail_on_candidate_truncation": True,
            "max_divergent_composite_key_blocks": 0,
            "max_divergent_duplicate_block_size": 25,
        },
    )
    session.add(contract)
    session.commit()
    return contract


def _entity(
    session: Session, project: Project, entity_type: str, name: str, **values: Any
) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        aliases=[],
        properties=values,
        mention_count=1,
        source_asset_kind="datatable",
        source_asset_id=uuid.uuid4(),
    )
    session.add(entity)
    session.commit()
    return entity


def _link(session: Session, record: Entity, target: Entity, **values: Any) -> EntityRelationship:
    link = EntityRelationship(
        tenant_id=record.tenant_id,
        project_id=record.project_id,
        from_entity_id=record.id,
        to_entity_id=target.id,
        relationship_type=values.pop("relationship_type", LINK),
        properties={},
        **values,
    )
    session.add(link)
    session.commit()
    return link


def _session_factory(session: Session) -> Any:
    @contextmanager
    def factory() -> Iterator[Session]:
        yield session

    return factory


def _refresh(session: Session, project: Project, entity_type: str | None = RECORD) -> None:
    promote_after_materialization(
        _session_factory(session),
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=None,
        entity_type_name=entity_type,
    )


def _live(session: Session, project: Project, entity_type: str = RECORD) -> set[str]:
    session.expire_all()
    return set(
        session.exec(
            select(col(Entity.canonical_name))
            .where(col(Entity.project_id) == project.id)
            .where(col(Entity.entity_type) == entity_type)
            .where(col(Entity.archived_at).is_(None))
        ).all()
    )


def _groups(session: Session, project: Project) -> list[set[uuid.UUID]]:
    return [
        set(group.entity_ids)
        for group in composite_key_groups(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name=RECORD,
            spec=SAME_PERSON_SAME_SPORT,
        )
    ]


# ------------------------------------------------------------------ the key


def test_a_related_entity_component_names_its_relationship() -> None:
    config = normalize_composite_key_config({"keys": [SAME_PERSON_SAME_SPORT]})
    assert config["keys"][0]["components"][0] == {
        "kind": "related_entity",
        "relationship_type": LINK,
    }
    with pytest.raises(InvalidResolutionContractError, match="requires a relationship_type"):
        normalize_composite_key_config(
            {"keys": [{"name": "k", "components": [{"kind": "related_entity"}]}]}
        )
    linked = SAME_PERSON_SAME_SPORT["components"][0]
    with pytest.raises(InvalidResolutionContractError, match="only one related_entity"):
        normalize_composite_key_config({"keys": [{"name": "k", "components": [linked, linked]}]})
    with pytest.raises(InvalidResolutionContractError, match="cannot exceed 4 keys"):
        normalize_composite_key_config(
            {"keys": [{**SAME_PERSON_SAME_SPORT, "name": f"k{index}"} for index in range(5)]}
        )


def test_only_one_shared_current_link_and_equal_values_pair_records(
    db_session: Session, project: Project
) -> None:
    person = _entity(db_session, project, "person", "Matthew Larkin")
    other = _entity(db_session, project, "person", "Another Person")
    long_name = _entity(db_session, project, RECORD, "Matthew Larkin", sport="basketball")
    short_name = _entity(db_session, project, RECORD, "Matt Larkin", sport="basketball")
    _link(db_session, long_name, person)
    _link(db_session, short_name, person)
    # Everything below shares something with the pair and still is not it.
    _link(db_session, _entity(db_session, project, RECORD, "Lane F", sport="football"), person)
    _entity(db_session, project, RECORD, "Unlinked", sport="basketball")
    ambiguous = _entity(db_session, project, RECORD, "Two people", sport="basketball")
    _link(db_session, ambiguous, person)
    _link(db_session, ambiguous, other)
    coached = _entity(db_session, project, RECORD, "Coached by", sport="basketball")
    _link(db_session, coached, person, relationship_type="coached_by")
    ended = _entity(db_session, project, RECORD, "Ended link", sport="basketball")
    _link(db_session, ended, person, valid_to=datetime.now(UTC) - timedelta(days=30))
    rejected = _entity(db_session, project, RECORD, "Rejected link", sport="basketball")
    _link(db_session, rejected, person, review_status="rejected")

    assert _groups(db_session, project) == [{long_name.id, short_name.id}]


def test_another_branchs_records_and_links_pair_nothing_on_main(
    db_session: Session, project: Project
) -> None:
    branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="roster")
    db_session.add(branch)
    db_session.commit()
    person = _entity(db_session, project, "person", "Matthew Larkin")
    main = _entity(db_session, project, RECORD, "Matthew Larkin", sport="basketball")
    _link(db_session, main, person)
    unlinked_on_main = _entity(db_session, project, RECORD, "M Lane", sport="basketball")
    with selected_branch_scope(branch.id):
        on_branch = _entity(db_session, project, RECORD, "Matt Larkin", sport="basketball")
        _link(db_session, on_branch, person)
        _link(db_session, unlinked_on_main, person)
        assert _groups(db_session, project) == [{main.id, unlinked_on_main.id, on_branch.id}]

    assert _groups(db_session, project) == []


def test_a_linked_record_key_needs_a_defined_relationship_and_one_type(
    db_session: Session, project: Project
) -> None:
    def create(entity_type: str) -> None:
        create_resolution_contract(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name=entity_type,
            strategy="deterministic_only",
            composite_key_config={"keys": [SAME_PERSON_SAME_SPORT]},
        )

    with pytest.raises(InvalidResolutionContractError, match="does not define"):
        create(RECORD)
    _athlete_ontology(db_session, project)
    create(RECORD)
    with pytest.raises(InvalidResolutionContractError, match="one entity type"):
        create("*")


# ----------------------------------------------------------------- the runs


def test_two_different_rows_of_one_sheet_still_block_the_merge(
    db_session: Session, project: Project, sent: list[uuid.UUID]
) -> None:
    _athlete_ontology(db_session, project)
    _contract(db_session, project, keys=[SAME_PERSON_SAME_SPORT])
    person = _entity(db_session, project, "person", "Matthew Larkin")
    sheet = uuid.uuid4()
    for season in ("2024", "2025"):
        record = _entity(
            db_session, project, RECORD, f"Lane {season}", sport="basketball", season=season
        )
        record.source_asset_id = sheet
        db_session.add(record)
        _link(db_session, record, person)
    _refresh(db_session, project)
    (run_id,) = sent
    execute_queued_resolution_run(db_session, run_id=run_id)

    assert len(_live(db_session, project)) == 2


def test_a_failed_run_is_asked_for_again_but_not_forever(
    db_session: Session, project: Project, sent: list[uuid.UUID]
) -> None:
    _athlete_ontology(db_session, project)
    _contract(db_session, project, keys=[SAME_PERSON_SAME_SPORT])
    person = _entity(db_session, project, "person", "Matthew Larkin")
    for name in ("Matthew Larkin", "Matt Larkin"):
        _link(db_session, _entity(db_session, project, RECORD, name, sport="basketball"), person)
    for asked in (1, 2, 3, 3):
        _refresh(db_session, project)
        assert len(sent) == asked
        run = db_session.get(EntityResolutionRun, sent[-1])
        assert run is not None
        run.status = RESOLUTION_RUN_FAILED
        db_session.add(run)
        db_session.commit()


def test_a_changed_link_merges_the_records_and_is_not_asked_twice(
    db_session: Session, project: Project, sent: list[uuid.UUID]
) -> None:
    _athlete_ontology(db_session, project)
    contract = _contract(db_session, project, keys=[SAME_PERSON_SAME_SPORT])
    contract.candidate_storage_policy = {"retain_decision_candidates": True}
    db_session.add(contract)
    db_session.commit()
    person = _entity(db_session, project, "person", "Matthew Larkin")
    first = _entity(db_session, project, RECORD, "Matthew Larkin", sport="basketball")
    second = _entity(db_session, project, RECORD, "Matt Larkin", sport="basketball", team="X")
    _link(db_session, first, person)

    _refresh(db_session, project)
    assert sent == []

    _link(db_session, second, person)
    _refresh(db_session, project, entity_type=None)
    assert len(sent) == 1
    run = db_session.get(EntityResolutionRun, sent[0])
    assert run is not None
    assert run.metadata_json["requested"]["trigger"]["kind"] == LINKED_RECORDS_TRIGGER

    # Closed without merging: the same groups are not asked about again.
    run.status = RESOLUTION_RUN_COMPLETED
    db_session.add(run)
    db_session.commit()
    _refresh(db_session, project)
    assert len(sent) == 1

    third = _entity(db_session, project, RECORD, "Matty Larkin", sport="basketball")
    _link(db_session, third, person)
    _refresh(db_session, project)
    assert len(sent) == 2
    execute_queued_resolution_run(db_session, run_id=sent[1])

    assert len(_live(db_session, project)) == 1
    # A reader of the pair may have no access to the person both link to.
    evidence = db_session.exec(select(col(EntityResolutionCandidate.evidence))).all()
    assert [item["values"] for item in evidence] == [["same linked record", "basketball"]] * 2
    promote_after_resolution_run(
        _session_factory(db_session), run_id=sent[1], project_branch_id=None
    )
    assert len(sent) == 2


def test_merging_the_people_merges_the_records_that_link_to_them(
    db_session: Session, project: Project, sent: list[uuid.UUID]
) -> None:
    _athlete_ontology(db_session, project)
    _contract(db_session, project, keys=[SAME_PERSON_SAME_SPORT])
    same_email = {
        "name": "same_email",
        "scope": "project",
        "components": [{"kind": "property", "path": "email"}],
    }
    _contract(db_session, project, entity_type="person", keys=[same_email])
    for name in ("Matthew Larkin", "Matt Larkin"):
        person = _entity(db_session, project, "person", name, email="lane@example.com")
        record = _entity(db_session, project, RECORD, name, sport="basketball")
        _link(db_session, record, person)
    _refresh(db_session, project)
    assert sent == []

    request_resolution_after_materialization(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        changed_entity_count=2,
        actor_id=None,
        materialization_run_id=uuid.uuid4(),
        mapping_id=uuid.uuid4(),
    )
    db_session.commit()
    _refresh(db_session, project, entity_type="person")
    (people_run,) = sent
    execute_queued_resolution_run(db_session, run_id=people_run)
    assert len(_live(db_session, project, "person")) == 1
    assert len(_live(db_session, project)) == 2

    promote_after_resolution_run(
        _session_factory(db_session), run_id=people_run, project_branch_id=None
    )
    assert len(sent) == 2
    execute_queued_resolution_run(db_session, run_id=sent[1])

    assert len(_live(db_session, project)) == 1


@pytest.mark.parametrize(
    ("scope", "starts"),
    [("project", True), ("source_asset", False)],
)
def test_an_operational_type_resolves_itself_only_by_a_cross_source_rule(
    db_session: Session, project: Project, scope: str, starts: bool
) -> None:
    _athlete_ontology(db_session, project)
    key = {"name": "row", "scope": scope, "components": [{"kind": "property", "path": "key"}]}
    contract = _contract(db_session, project, keys=[key])
    for source in ("a", "b"):
        _entity(db_session, project, RECORD, f"Record {source}", key="lane|basketball")

    outcome = request_resolution_after_materialization(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=RECORD,
        changed_entity_count=2,
        actor_id=None,
        materialization_run_id=uuid.uuid4(),
        mapping_id=uuid.uuid4(),
    )
    db_session.commit()
    assert outcome.details["outcome"] == ("enqueued" if starts else "skipped")
    if not starts:
        assert outcome.details["reason"] == SKIP_OPERATIONAL_TYPE

    # Changing the rule asks for a run on its own, once an earlier run exists.
    for run in db_session.exec(select(EntityResolutionRun)).all():
        db_session.delete(run)
    db_session.add(
        EntityResolutionRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            contract_id=contract.id,
            contract_version=1,
            entity_type_name=RECORD,
            status=RESOLUTION_RUN_COMPLETED,
            counts={},
            metadata_json={},
        )
    )
    contract.enabled = False
    db_session.add(contract)
    db_session.commit()
    _contract(db_session, project, keys=[key], version=2)
    assert bool(request_runs_for_policy_changes(db_session)) is starts
