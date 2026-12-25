"""A cluster's survivor is elected once and recorded (guarantee G6).

Mutable counts (mention and document counts) decide a genuinely new cluster and
nothing after that. Each test drives one path that used to be able to move a
survivor: a later revision, a parentless replay, a checkpoint, and a person's
decision, which is the only thing that may change it.
"""

from __future__ import annotations

import random
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    EntityResolutionDecision,
)
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_INACTIVE,
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    RESOLUTION_RUN_COMPLETED,
    EntityGraphRevision,
    EntityResolutionCandidate,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.knowledge.relationship_type_definitions import (
    CARDINALITY_MANY_TO_MANY,
    RelationshipTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_survivors import survivor_ids
from backend.modules.ontology.identity_resolution.revisions.revision_checkpoint import (
    create_checkpoint_entity_graph_revision,
)
from backend.modules.ontology.identity_resolution.revisions.revision_components import (
    _canonical_entity_id,
)
from backend.modules.ontology.identity_resolution.revisions.revision_decision_ranks import (
    _entity_canonical_ranks,
    _entity_relationship_requirements,
)
from backend.modules.ontology.identity_resolution.revisions.revision_decisions import (
    _apply_accepted_decision_memberships,
)
from backend.modules.ontology.identity_resolution.revisions.revision_fast_pairs import (
    apply_disjoint_pair_memberships_if_possible,
)
from backend.modules.ontology.identity_resolution.revisions.revision_helpers import (
    _next_revision_number,
)
from backend.modules.ontology.identity_resolution.revisions.revisions import (
    activate_entity_graph_revision,
    create_entity_graph_revision,
    ensure_baseline_entity_graph_revision,
)
from backend.modules.ontology.identity_resolution.revisions.survivor_elections import (
    ELECTION_SOURCE_METADATA_KEY,
    effective_elections,
    election_source_revision_id,
)
from backend.modules.ontology.identity_resolution.revisions.survivor_ranking import (
    SURVIVOR_RANK_CRITERIA,
    survivor_precedes_sql,
    survivor_rank_key,
)
from backend.modules.ontology.identity_resolution.type_scope import entity_type_parent_map
from backend.modules.ontology.identity_resolution.types import IdentityResolutionError
from backend.modules.ontology.identity_resolution.types_identifiers import pair_key
from backend.modules.ontology.resolution.decision_repair import _compile_repair_revision
from backend.modules.ontology.resolution.manual_merge_batch import merge_entity_batch
from backend.tests.support.database_roles import system_scope
from backend.tests.unit.ontology.ontology_resolution_test_helpers import make_entity

pytestmark = pytest.mark.integration


def _accept(
    session: Session,
    project: Project,
    source: Entity,
    candidate: Entity,
    *,
    winner: Entity | None = None,
) -> EntityResolutionDecision:
    """An automated accepted decision. With no winner the compiler elects."""

    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=source.entity_type,
        pair_key=pair_key(source.id, candidate.id),
        source_entity_id=source.id,
        candidate_entity_id=candidate.id,
        winner_entity_id=winner.id if winner is not None else None,
        retired_entity_id=(
            (candidate.id if winner.id == source.id else source.id) if winner is not None else None
        ),
        source_kind="test",
        evidence_label="test",
        evidence_value="test",
        status=RESOLUTION_DECISION_ACCEPTED,
        decided_at=datetime.now(UTC),
    )
    session.add(decision)
    session.flush()
    return decision


def _apply(session: Session, project: Project, *decisions: EntityResolutionDecision):
    revision = create_entity_graph_revision(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_kind="entity_resolution_decision",
        source_decision_ids=[decision.id for decision in decisions],
    )
    return activate_entity_graph_revision(
        session, revision_id=revision.id, tenant_id=project.tenant_id
    )


def _canonical_of(session: Session, project: Project, *entities: Entity) -> list[uuid.UUID]:
    survivors = survivor_ids(
        session, project_id=project.id, entity_ids=[entity.id for entity in entities]
    )
    return [survivors[entity.id] for entity in entities]


def _election(session: Session, revision_id: uuid.UUID, survivor: Entity | uuid.UUID) -> dict:
    row = (
        session.execute(
            text(
                "SELECT reason, source_decision_id, elected_in_revision_id "
                "FROM entity_graph_revision_elections "
                "WHERE revision_id = :revision AND survivor_entity_id = :survivor"
            ),
            {
                "revision": revision_id,
                "survivor": survivor.id if isinstance(survivor, Entity) else survivor,
            },
        )
        .mappings()
        .one_or_none()
    )
    return dict(row) if row is not None else {}


def _set_counts(session: Session, entity: Entity, *, mentions: int) -> None:
    entity.mention_count = mentions
    session.add(entity)
    session.flush()


def test_survivor_survives_count_changes_and_a_parentless_replay(
    db_session: Session, project: Project
) -> None:
    larger = make_entity(db_session, project, "Iris Novak", mentions=10)
    smaller = make_entity(db_session, project, "I. Novak", mentions=1)
    third = make_entity(db_session, project, "Iris N.", mentions=1)
    first = _accept(db_session, project, larger, smaller)
    first_revision = _apply(db_session, project, first)

    assert _canonical_of(db_session, project, smaller) == [larger.id]
    recorded = _election(db_session, first_revision.id, larger)
    assert recorded["reason"] == "ranked"
    assert recorded["elected_in_revision_id"] == first_revision.id

    # The member now outranks the survivor on counts, and a new decision joins
    # a third entity to the cluster through the member.
    _set_counts(db_session, smaller, mentions=500)
    second = _accept(db_session, project, smaller, third)
    second_revision = _apply(db_session, project, second)

    assert _canonical_of(db_session, project, smaller, third) == [larger.id, larger.id]
    carried = _election(db_session, second_revision.id, larger)
    assert carried["reason"] == "inherited"
    assert carried["elected_in_revision_id"] == first_revision.id

    # A parentless replay of every accepted decision follows the revision it
    # repairs. Without a recorded source the same replay ranks by counts.
    repaired = _compile_repair_revision(
        db_session,
        decision=second,
        previous_revision=second_revision,
        source_decision_ids=[first.id, second.id],
        actor_id=None,
    )
    assert repaired.parent_revision_id is None
    assert repaired.metadata_json[ELECTION_SOURCE_METADATA_KEY] == str(second_revision.id)
    activate_entity_graph_revision(db_session, revision_id=repaired.id, tenant_id=project.tenant_id)
    assert _canonical_of(db_session, project, smaller, third) == [larger.id, larger.id]
    assert _election(db_session, repaired.id, larger)["reason"] == "inherited"

    control = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=_next_revision_number(
            db_session, tenant_id=project.tenant_id, project_id=project.id
        ),
        status=GRAPH_REVISION_INACTIVE,
        source_kind="control",
    )
    db_session.add(control)
    db_session.flush()
    _apply_accepted_decision_memberships(
        db_session,
        revision=control,
        source_run_id=None,
        source_decision_id=None,
        source_decision_ids=[first.id, second.id],
        include_archived_rank_candidates=True,
    )
    canonical = db_session.execute(
        text(
            "SELECT DISTINCT canonical_entity_id FROM entity_graph_revision_memberships "
            "WHERE revision_id = :revision"
        ),
        {"revision": control.id},
    ).scalar_one()
    assert canonical == smaller.id, "the control must show counts would have moved the survivor"


def test_checkpoint_carries_elections_forward_and_never_ranks(
    db_session: Session, project: Project
) -> None:
    larger = make_entity(db_session, project, "Theo Grant", mentions=10)
    smaller = make_entity(db_session, project, "T. Grant", mentions=1)
    other = make_entity(db_session, project, "Maya Chen", mentions=3)
    twin = make_entity(db_session, project, "M. Chen", mentions=2)
    first = _accept(db_session, project, larger, smaller)
    second = _accept(db_session, project, other, twin)
    original = _apply(db_session, project, first, second)

    # Counts flip before the checkpoint, so a fresh ranking would elect the
    # other member of each cluster.
    _set_counts(db_session, smaller, mentions=900)
    _set_counts(db_session, twin, mentions=900)
    checkpoint = create_checkpoint_entity_graph_revision(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    )
    assert checkpoint.parent_revision_id is None
    copied = {
        record.survivor_entity_id: record
        for record in effective_elections(
            db_session, revision_id=checkpoint.id, project_id=project.id
        )
    }
    assert set(copied) == {larger.id, other.id}
    for survivor in (larger, other):
        row = _election(db_session, checkpoint.id, survivor)
        assert row["reason"] == "ranked"
        assert row["elected_in_revision_id"] == original.id

    before = db_session.execute(
        text("SELECT count(*) FROM entity_graph_revision_elections WHERE revision_id = :id"),
        {"id": checkpoint.id},
    ).scalar_one()
    activate_entity_graph_revision(
        db_session, revision_id=checkpoint.id, tenant_id=project.tenant_id
    )
    after = db_session.execute(
        text("SELECT count(*) FROM entity_graph_revision_elections WHERE revision_id = :id"),
        {"id": checkpoint.id},
    ).scalar_one()
    assert before == after == 2
    assert _canonical_of(db_session, project, smaller, twin) == [larger.id, other.id]

    # A later revision descends from the checkpoint and still keeps them.
    third = make_entity(db_session, project, "T. G.", mentions=2)
    later = _apply(db_session, project, _accept(db_session, project, smaller, third))
    assert _canonical_of(db_session, project, third) == [larger.id]
    assert _election(db_session, later.id, larger)["elected_in_revision_id"] == original.id


def test_only_a_person_changes_a_survivor_and_the_old_survivor_redirects(
    db_session: Session, project: Project
) -> None:
    # The resolution worker applies merges as the system, so the whole flow does.
    with system_scope(db_session):
        _person_changes_the_survivor(db_session, project)


def _person_changes_the_survivor(db_session: Session, project: Project) -> None:
    incumbent = make_entity(db_session, project, "Iris Novak", mentions=10)
    member = make_entity(db_session, project, "I. Novak", mentions=1)
    newcomer = make_entity(db_session, project, "Iris M. Novak", mentions=1)
    straggler = make_entity(db_session, project, "Iris N.", mentions=1)
    first_revision = _apply(db_session, project, _accept(db_session, project, incumbent, member))
    assert _canonical_of(db_session, project, member) == [incumbent.id]

    merge_entity_batch(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        keeper_entity_id=newcomer.id,
        duplicate_entity_ids=[incumbent.id],
        actor_id=None,
        canonical_name=None,
        note="the newcomer is the record of truth",
    )

    # The old survivor and its member both answer to the person's keeper.
    assert _canonical_of(db_session, project, incumbent, member, newcomer) == [newcomer.id] * 3
    active = db_session.execute(
        text(
            "SELECT revision.id FROM projects project "
            "JOIN entity_graph_revisions revision "
            "ON revision.id = project.active_entity_graph_revision_id "
            "WHERE project.id = :project"
        ),
        {"project": project.id},
    ).scalar_one()
    human = _election(db_session, active, newcomer)
    assert human["reason"] == "human_decision"
    assert human["source_decision_id"] is not None
    assert human["elected_in_revision_id"] == active
    assert _election(db_session, first_revision.id, incumbent)["reason"] == "ranked"

    # Counts and later ranked decisions leave the person's choice alone.
    _set_counts(db_session, incumbent, mentions=10_000)
    later = _apply(db_session, project, _accept(db_session, project, incumbent, straggler))
    assert _canonical_of(db_session, project, straggler, incumbent) == [newcomer.id] * 2
    inherited = _election(db_session, later.id, newcomer)
    assert inherited["reason"] == "inherited"
    assert inherited["elected_in_revision_id"] == active

    # A replay of every accepted decision, the old and the person's, restates
    # both keepers; the recorded survivor settles which one holds.
    decisions = [
        row[0]
        for row in db_session.execute(
            text(
                "SELECT id FROM entity_resolution_decisions "
                "WHERE project_id = :project AND status = 'accepted' ORDER BY id"
            ),
            {"project": project.id},
        )
    ]
    repaired = _compile_repair_revision(
        db_session,
        decision=db_session.get(EntityResolutionDecision, decisions[0]),
        previous_revision=later,
        source_decision_ids=decisions,
        actor_id=None,
    )
    activate_entity_graph_revision(db_session, revision_id=repaired.id, tenant_id=project.tenant_id)
    assert _canonical_of(db_session, project, incumbent, member, straggler) == [newcomer.id] * 3


def test_a_person_keeper_in_a_run_outranks_counts_and_baseline_records_nothing(
    db_session: Session, project: Project
) -> None:
    ensure_baseline_entity_graph_revision(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    )
    baseline = db_session.get(EntityGraphRevision, project.active_entity_graph_revision_id)
    activate_entity_graph_revision(
        db_session, revision_id=baseline.id, tenant_id=project.tenant_id, force=True
    )
    assert effective_elections(db_session, revision_id=baseline.id, project_id=project.id) == []

    popular = make_entity(db_session, project, "Maya Chen", mentions=10)
    chosen = make_entity(db_session, project, "M. Chen", mentions=1)
    other = make_entity(db_session, project, "Maya C.", mentions=1)
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        version=1,
        strategy="deterministic_only",
    )
    db_session.add(contract)
    db_session.flush()
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name="person",
        status=RESOLUTION_RUN_COMPLETED,
        counts={},
    )
    db_session.add(run)
    db_session.flush()
    # A person kept `chosen` over the better supported `popular`; a model
    # decision in the same run then joins `other` to `popular`.
    human = _accept(db_session, project, popular, chosen, winner=chosen)
    human.protected = True
    human.resolution_disposition = "manual"
    human.resolution_run_id = run.id
    automated = _accept(db_session, project, popular, other, winner=popular)
    automated.resolution_run_id = run.id
    db_session.flush()

    revision = create_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_kind="entity_resolution_run",
        source_run_id=run.id,
    )
    assert revision.metadata_json["membership_apply_strategy"] == "component_union"
    activate_entity_graph_revision(db_session, revision_id=revision.id, tenant_id=project.tenant_id)
    assert _canonical_of(db_session, project, popular, other) == [chosen.id, chosen.id]
    assert _election(db_session, revision.id, chosen)["reason"] == "human_decision"


def _definitions(session: Session, project: Project) -> None:
    for name, parent in (
        ("organization", None),
        ("food_facility", "organization"),
        ("warehouse", "organization"),
        ("place", None),
        ("pavilion", "place"),
    ):
        session.add(
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=name,
                display_name=name,
                parent_type=parent,
            )
        )
    for name, from_type, to_type in (
        ("owned_by", "*", "organization"),
        ("stores_for", "*", "warehouse"),
    ):
        session.add(
            RelationshipTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=name,
                display_name=name,
                from_entity_type=from_type,
                to_entity_type=to_type,
                cardinality=CARDINALITY_MANY_TO_MANY,
            )
        )
    session.flush()


_EPOCH = datetime(2024, 1, 1, tzinfo=UTC)


def _parity_cases() -> list[dict]:
    """Each case: the two entities' attributes, and a relationship to add."""

    return [
        {"id": "mentions", "winner": "right", "left": {"mentions": 5}, "right": {"mentions": 9}},
        {
            "id": "documents",
            "winner": "left",
            "left": {"mentions": 4, "documents": 3},
            "right": {"mentions": 4, "documents": 1},
        },
        {
            "id": "created_at",
            "winner": "right",
            "left": {"created_at": _EPOCH + timedelta(days=3)},
            "right": {"created_at": _EPOCH},
        },
        {"id": "all_equal", "left": {"created_at": _EPOCH}, "right": {"created_at": _EPOCH}},
        {
            "id": "type_depth",
            "winner": "right",
            "left": {"entity_type": "organization", "mentions": 50},
            "right": {"entity_type": "food_facility", "mentions": 1},
        },
        {
            "id": "penalty_beats_counts",
            "winner": "right",
            "left": {"entity_type": "food_facility", "mentions": 50},
            "right": {"entity_type": "warehouse", "mentions": 1},
            "relationship": ("stores_for", "right"),
        },
        {
            "id": "penalty_beats_depth",
            "winner": "right",
            "left": {"entity_type": "pavilion", "mentions": 1},
            "right": {"entity_type": "organization", "mentions": 1},
            "relationship": ("owned_by", "left"),
        },
        {
            "id": "compatible_requirement",
            "winner": "left",
            "left": {"entity_type": "food_facility", "mentions": 1},
            "right": {"entity_type": "organization", "mentions": 50},
            "relationship": ("owned_by", "right"),
        },
    ]


@pytest.mark.parametrize("swap", [False, True], ids=["left_first", "right_first"])
@pytest.mark.parametrize("case", _parity_cases(), ids=lambda case: case["id"])
def test_component_and_fast_pair_paths_elect_the_same_survivor(
    db_session: Session, project: Project, case: dict, swap: bool
) -> None:
    _definitions(db_session, project)
    attributes = {"entity_type": "person", "mentions": 1, "documents": 0}
    left = make_entity(db_session, project, "Left", **{**attributes, **case["left"]})
    right = make_entity(db_session, project, "Right", **{**attributes, **case["right"]})
    anchor = make_entity(db_session, project, "Anchor", entity_type="organization")
    if "relationship" in case:
        relationship_type, side = case["relationship"]
        target = {"left": left, "right": right}[side]
        db_session.add(
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=anchor.id,
                to_entity_id=target.id,
                relationship_type=relationship_type,
            )
        )
        db_session.flush()
    source, candidate = (right, left) if swap else (left, right)

    baseline = create_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_kind="parity_component",
    )
    ranks = _entity_canonical_ranks(
        db_session, revision=baseline, entity_ids=[source.id, candidate.id]
    )
    component = _canonical_entity_id(
        [source.id, candidate.id],
        ranks_by_entity_id=ranks,
        relationship_requirements_by_entity_id=_entity_relationship_requirements(
            db_session, revision=baseline, entity_ids=[source.id, candidate.id]
        ),
        parent_by_type=entity_type_parent_map(
            db_session, tenant_id=project.tenant_id, project_id=project.id
        ),
    )

    decision = _accept(db_session, project, source, candidate)
    fast = create_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_kind="parity_fast_pair",
    )
    applied = apply_disjoint_pair_memberships_if_possible(
        db_session,
        revision=fast,
        candidates=[
            EntityResolutionCandidate(
                action=RESOLUTION_CANDIDATE_AUTO_MERGE,
                decision_id=decision.id,
                source_entity_id=source.id,
                candidate_entity_id=candidate.id,
            )
        ],
        timestamp=datetime.now(UTC),
    )
    assert applied is True
    elected = db_session.execute(
        text(
            "SELECT canonical_entity_id FROM entity_graph_revision_memberships "
            "WHERE revision_id = :revision"
        ),
        {"revision": fast.id},
    ).scalar_one()
    assert elected == component
    if "winner" in case:
        assert component == {"left": left, "right": right}[case["winner"]].id

    activated = activate_entity_graph_revision(
        db_session, revision_id=fast.id, tenant_id=project.tenant_id
    )
    assert [
        r.survivor_entity_id
        for r in effective_elections(db_session, revision_id=fast.id, project_id=project.id)
    ] == [component]
    assert _election(db_session, activated.id, component)["reason"] == "ranked"


def test_ranking_sql_and_python_orders_agree_on_random_rows(db_session: Session) -> None:
    rng = random.Random(6)
    rows = [
        {
            "relationship_penalty": rng.randint(0, 2),
            "type_depth": rng.randint(0, 2),
            "mention_count": rng.randint(0, 2),
            "source_document_count": rng.randint(0, 2),
            "created_at": _EPOCH + timedelta(days=rng.randint(0, 2)),
            "entity_id": uuid.UUID(int=rng.getrandbits(128)),
        }
        for _ in range(300)
    ]
    pairs = [(rng.choice(rows), rng.choice(rows)) for _ in range(500)]
    names = [criterion.name for criterion in SURVIVOR_RANK_CRITERIA]
    casts = {
        "relationship_penalty": "int",
        "type_depth": "int",
        "mention_count": "int",
        "source_document_count": "int",
        "created_at": "timestamptz",
        "entity_id": "uuid",
    }
    values = ", ".join(
        "("
        + ", ".join(
            [str(index)]
            + [f"CAST(:{side}{index}_{name} AS {casts[name]})" for side in "lr" for name in names]
        )
        + ")"
        for index in range(len(pairs))
    )
    columns = ", ".join(["position", *(f"{side}_{name}" for side in "lr" for name in names)])
    left_wins = survivor_precedes_sql(
        {name: f"pair.l_{name}" for name in names}, {name: f"pair.r_{name}" for name in names}
    )
    params = {
        f"{side}{index}_{name}": row[name]
        for index, pair in enumerate(pairs)
        for side, row in zip("lr", pair, strict=True)
        for name in names
    }
    results = [
        row.left_wins
        for row in db_session.execute(
            text(
                f"SELECT {left_wins} AS left_wins FROM (VALUES {values}) AS pair({columns}) "
                "ORDER BY pair.position"
            ),
            params,
        )
    ]
    expected = [survivor_rank_key(**a) <= survivor_rank_key(**b) for a, b in pairs]
    assert results == expected


@pytest.mark.parametrize("source", ["not-a-uuid", "missing", "other_tenant"])
def test_a_corrupt_election_source_is_refused(
    db_session: Session, project: Project, source: str
) -> None:
    other = EntityGraphRevision(
        tenant_id=uuid.uuid4(),
        project_id=project.id,
        revision_number=2,
        status=GRAPH_REVISION_INACTIVE,
        source_kind="elsewhere",
    )
    db_session.add(other)
    db_session.flush()
    named = {
        "not-a-uuid": "not-a-uuid",
        "missing": str(uuid.uuid4()),
        "other_tenant": str(other.id),
    }[source]
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_INACTIVE,
        source_kind="operator_repair",
        metadata_json={ELECTION_SOURCE_METADATA_KEY: named},
    )
    with pytest.raises(IdentityResolutionError):
        election_source_revision_id(db_session, revision)
