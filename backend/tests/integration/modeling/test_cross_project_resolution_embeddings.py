"""Cross-project resolution runs the contract's embedding lane against the target.

``Bill Smith`` and ``William Smith`` share too few trigrams for the name lanes,
so only the embedding lane can propose the pair: the same ANN query, frontier,
and embedding refresh a within-project run uses, with the neighbour side read
from the target project's Main.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entity_embeddings import EMBEDDING_DIMENSION
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_COMPLETED,
    EntityResolutionCandidate,
)
from backend.modules.ontology.cross_project_resolution import blocking
from backend.modules.ontology.identity_resolution.candidates import embedding_reconciliation
from backend.modules.ontology.identity_resolution.types import InvalidResolutionContractError
from backend.tests.integration.ontology.test_cross_project_resolution import (
    Pair,
    _execute,
    _run,
    blocked_for,
)
from backend.tests.integration.ontology.test_cross_project_resolution import (
    pair as pair,
)
from backend.tests.support.branch_main_writes import new_branch
from backend.tests.support.cross_project_world import add_entity

pytestmark = pytest.mark.integration

MODEL_VERSION = "cross-project-test-v1"
EMBEDDING_SETTINGS = {
    "blocking_rules": ["canonical_name_normalized", "embedding_ann"],
    "embedding_model": "cross-project-test",
    "embedding_model_version": MODEL_VERSION,
    "embedding_max_distance": 0.3,
}


def fake_embed(texts: list[str], **_: object) -> list[list[float]]:
    """One direction per person: both spellings of Bill Smith share one."""

    vectors = []
    for rendered in texts:
        lowered = rendered.lower()
        if "smith" in lowered and ("bill" in lowered or "william" in lowered):
            slot = 0
        else:
            slot = 1 + sum(map(ord, lowered.split("\n")[0])) % (EMBEDDING_DIMENSION - 1)
        vector = [0.0] * EMBEDDING_DIMENSION
        vector[slot] = 1.0
        vectors.append(vector)
    return vectors


@pytest.fixture
def embedding_pair(db_session: Session, pair: Pair, monkeypatch: pytest.MonkeyPatch) -> Pair:
    monkeypatch.setattr(
        embedding_reconciliation,
        "entity_embedder_from_blocking_config",
        lambda *_args, **_kwargs: (fake_embed, MODEL_VERSION),
    )
    pair.io["Bill Smith"] = add_entity(db_session, pair.project, "Bill Smith", "person")
    pair.roster["William Smith"] = add_entity(db_session, pair.hub, "William Smith", "person")
    pair.contract.splink_blocking_config = dict(EMBEDDING_SETTINGS)
    db_session.commit()
    return pair


def _embedded(session: Session, project_id) -> dict:
    rows = session.execute(
        text(
            "SELECT entity_id, project_branch_id FROM entity_embeddings "
            "WHERE project_id = :project AND model_version = :model"
        ),
        {"project": project_id, "model": MODEL_VERSION},
    ).all()
    return {row.entity_id: row.project_branch_id for row in rows}


def test_a_branch_run_embeds_both_sides_and_blocks_on_the_target_embeddings(
    db_session: Session, embedding_pair: Pair, session_factory
) -> None:
    w = embedding_pair
    branch = new_branch(db_session, w.project)

    with selected_branch_scope(branch.id):
        run = _execute(db_session, _run(db_session, w), session_factory)
        candidates = db_session.exec(
            select(EntityResolutionCandidate).where(col(EntityResolutionCandidate.run_id) == run.id)
        ).all()

    assert run.status == RESOLUTION_RUN_COMPLETED, run.error_text
    # The target's vectors are written on its Main, the source's on the run's branch.
    target_vectors = _embedded(db_session, w.hub.id)
    assert set(target_vectors) == {entity.id for entity in w.roster.values()}
    assert set(target_vectors.values()) == {None}
    assert set(_embedded(db_session, w.project.id).values()) == {branch.id}
    assert run.counts["target_embeddings_embedded"] == len(w.roster)
    lanes = {
        (row.source_entity_id, row.candidate_entity_id): row.evidence["blocking_lanes"]
        for row in candidates
    }
    assert lanes[(w.io["Bill Smith"].id, w.roster["William Smith"].id)] == ["embedding_ann"]
    assert run.counts["lane_pairs"]["embedding_ann"] >= 1
    assert run.counts["embedding_ann_neighbour_embedded_entities"] == len(w.roster)


def test_a_branch_owned_contract_survives_the_target_side_refresh_on_main(
    db_session: Session, embedding_pair: Pair, session_factory
) -> None:
    """The contract the run uses may exist only on its branch, invisible from Main.

    The source side's batch commits expire it; the target side then runs with
    Main selected and must not reload it there.
    """

    w = embedding_pair
    branch = new_branch(db_session, w.project)
    db_session.execute(
        text("UPDATE entity_resolution_contracts SET project_branch_id = :branch WHERE id = :id"),
        {"branch": branch.id, "id": w.contract.id},
    )
    db_session.commit()

    with selected_branch_scope(branch.id):
        run = _execute(db_session, _run(db_session, w), session_factory)

    assert run.status == RESOLUTION_RUN_COMPLETED, run.error_text
    assert run.counts["source_embeddings_embedded"] == len(w.io)
    assert run.counts["target_embeddings_embedded"] == len(w.roster)


def test_embedding_coverage_counts_an_entity_once_with_main_and_branch_vectors(
    db_session: Session, embedding_pair: Pair, session_factory
) -> None:
    """A Main run embeds the source on Main; a later branch run adds branch vectors.

    The branch then sees two vectors per source entity, and coverage must still
    report entities, never more embedded than live.
    """

    w = embedding_pair
    main_run = _execute(db_session, _run(db_session, w), session_factory)
    assert main_run.status == RESOLUTION_RUN_COMPLETED, main_run.error_text
    branch = new_branch(db_session, w.project)

    with selected_branch_scope(branch.id):
        run = _execute(db_session, _run(db_session, w), session_factory)

    assert run.status == RESOLUTION_RUN_COMPLETED, run.error_text
    assert run.counts["source_embeddings_embedded"] == len(w.io)
    assert run.counts["embedding_ann_total_entities"] == len(w.io)
    assert run.counts["embedding_ann_embedded_entities"] == len(w.io)


def test_the_embedding_lane_never_pairs_a_source_with_its_own_project(
    db_session: Session, embedding_pair: Pair, session_factory
) -> None:
    w = embedding_pair
    # Same vector as Bill Smith, in the source project: a within-project twin.
    add_entity(db_session, w.project, "William Smith", "person")
    db_session.commit()
    _execute(db_session, _run(db_session, w), session_factory)

    blocked = blocked_for(db_session, w)

    hub_ids = {entity.id for entity in w.roster.values()}
    assert blocked.pairs
    assert all(target in hub_ids for _source, target in blocked.pairs)


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        ({"embedding_provider": "lodge_model_asset"}, "model asset"),
        ({"embedding_ann_backend": "remote"}, "indexes one project at a time"),
    ],
)
def test_embedding_backends_bound_to_one_project_are_refused(settings: dict, message: str) -> None:
    with pytest.raises(InvalidResolutionContractError, match=message):
        blocking.require_cross_project_blocking({**EMBEDDING_SETTINGS, **settings})
