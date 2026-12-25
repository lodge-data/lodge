"""ANN embedding blocking: refresh idempotency, KNN pairs, run wiring."""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import event, text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_embeddings import EntityEmbedding
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_REJECTED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    EntityGraphRevision,
    EntityGraphRevisionMembership,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.candidates import (
    embedding_blocking,
)
from backend.modules.ontology.identity_resolution.candidates.embedding_blocking import (
    EMBEDDING_DIMENSION,
    embedding_blocked_candidate_pairs,
    refresh_entity_embeddings,
    render_entity_for_embedding,
)

MODEL_VERSION = "encoder-test-v1"


def _vector(seed: float) -> list[float]:
    """Unit-ish vector whose direction is controlled by the seed."""

    vector = [0.0] * EMBEDDING_DIMENSION
    vector[0] = 1.0
    vector[1] = seed
    return vector


# Pseudonym pair: different names, near-identical vectors (the encoder's
# job); the organization sits far away in embedding space.
_VECTOR_BY_NAME = {
    "Mark Millbrook, M.D.": _vector(0.01),
    "Dr. M": _vector(0.02),
    "Acme Health": _vector(50.0),
}


def _embed_texts(texts: list[str]) -> list[list[float]]:
    vectors = []
    for rendered_text in texts:
        name = rendered_text.split(" | ")[0]
        vectors.append(_VECTOR_BY_NAME[name])
    return vectors


def _add_entity(db_session: Session, project: Project, name: str) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name=name,
        aliases=[],
        properties={},
        mention_count=1,
    )
    db_session.add(entity)
    db_session.flush()
    return entity


def test_embedding_ann_uses_calibrated_top_k_default(monkeypatch) -> None:
    from types import SimpleNamespace

    from backend.modules.ontology.identity_resolution.candidates import (
        embedding_blocking,
    )
    from backend.modules.ontology.identity_resolution.candidates.blocking import (
        BlockedCandidatePairsResult,
    )
    from backend.modules.ontology.identity_resolution.candidates.candidates import (
        DEFAULT_EMBEDDING_FRONTIER_K,
        DEFAULT_EMBEDDING_TOP_K,
        _embedding_candidate_result,
    )

    observed: list[tuple[int, int | None, bool]] = []

    def fake_embedding_blocked_candidate_pairs(
        *args,
        safety_cap: int,
        frontier_k: int | None,
        exclude_existing_decisions: bool,
        **kwargs,
    ):
        observed.append((safety_cap, frontier_k, exclude_existing_decisions))
        return BlockedCandidatePairsResult(pair_keys=[], entity_ids=set(), stats={})

    monkeypatch.setattr(
        embedding_blocking,
        "embedding_blocked_candidate_pairs",
        fake_embedding_blocked_candidate_pairs,
    )
    run = SimpleNamespace(tenant_id="tenant", project_id="project")
    contract = SimpleNamespace(id=uuid4(), version=1, entity_type_name="person")
    settings = {
        "blocking_rules": ["embedding_ann"],
        "embedding_model_version": MODEL_VERSION,
    }

    _embedding_candidate_result(object(), run=run, contract=contract, settings=settings)
    _embedding_candidate_result(
        object(),
        run=run,
        contract=contract,
        settings={**settings, "embedding_top_k": 42},
    )
    capped = _embedding_candidate_result(
        object(),
        run=run,
        contract=contract,
        settings={
            **settings,
            "embedding_top_k": 64,
            "embedding_reservoir_ceiling": 64,
        },
        safety_cap_multiplier=16,
    )

    # The frontier is named by constant, not by literal: this test is about the
    # reservoir varying while the frontier does not, so tuning the frontier
    # default should not land here as a failure.
    assert observed == [
        (DEFAULT_EMBEDDING_TOP_K, DEFAULT_EMBEDDING_FRONTIER_K, True),
        (42, DEFAULT_EMBEDDING_FRONTIER_K, True),
        (64, DEFAULT_EMBEDDING_FRONTIER_K, True),
    ]
    assert capped.stats["embedding_reservoir_ceiling"] == 64


def test_refresh_upserts_skips_unchanged_and_prunes_archived(
    db_session: Session, project: Project
) -> None:
    keeper = _add_entity(db_session, project, "Mark Millbrook, M.D.")
    pseudonym = _add_entity(db_session, project, "Dr. M")
    org = _add_entity(db_session, project, "Acme Health")

    stats = refresh_entity_embeddings(
        db_session,
        _embed_texts,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        model_version=MODEL_VERSION,
    )
    assert stats["embedded"] == 3
    assert stats["skipped"] == 0

    # Second run: everything unchanged -> all skipped.
    stats = refresh_entity_embeddings(
        db_session,
        _embed_texts,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        model_version=MODEL_VERSION,
    )
    assert stats["embedded"] == 0
    assert stats["skipped"] == 3

    # Archive one entity: its embedding is pruned on the next refresh.
    from backend.models.base import utcnow

    org.archived_at = utcnow()
    db_session.add(org)
    db_session.flush()
    stats = refresh_entity_embeddings(
        db_session,
        _embed_texts,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        model_version=MODEL_VERSION,
    )
    assert stats["removed"] == 1
    assert stats["skipped"] == 2

    blocked = embedding_blocked_candidate_pairs(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        model_version=MODEL_VERSION,
        safety_cap=5,
        max_distance=0.05,
        max_candidate_pairs=100,
    )
    expected_pair = ":".join(sorted([str(keeper.id), str(pseudonym.id)]))
    assert blocked.pair_keys == [expected_pair]
    assert blocked.entity_ids == {keeper.id, pseudonym.id}
    assert blocked.stats["candidate_pairs"] == 1
    assert blocked.stats["candidate_pairs_truncated"] is False


def test_branch_refresh_uses_exact_embedding_partition_and_visible_entities(
    db_session: Session, project: Project
) -> None:
    main = _add_entity(db_session, project, "Mark Millbrook, M.D.")
    refresh_entity_embeddings(
        db_session,
        _embed_texts,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        model_version=MODEL_VERSION,
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Embedding refresh",
    )
    sibling = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Unrelated branch",
    )
    db_session.add_all((branch, sibling))
    db_session.flush()
    with selected_branch_scope(sibling.id):
        _add_entity(db_session, project, "Acme Health")
    with selected_branch_scope(branch.id):
        branch_entity = _add_entity(db_session, project, "Dr. M")
        first = refresh_entity_embeddings(
            db_session,
            _embed_texts,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="person",
            model_version=MODEL_VERSION,
        )
        second = refresh_entity_embeddings(
            db_session,
            _embed_texts,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="person",
            model_version=MODEL_VERSION,
        )
        rows = db_session.exec(
            select(EntityEmbedding).where(col(EntityEmbedding.project_branch_id) == branch.id)
        ).all()

    assert first["embedded"] == 2
    assert second["embedded"] == 0
    assert second["skipped"] == 2
    assert {row.entity_id for row in rows} == {main.id, branch_entity.id}


def test_refresh_persists_each_embedding_batch_with_one_multirow_statement(
    db_session: Session, project: Project
) -> None:
    for index in range(3):
        _add_entity(db_session, project, f"Entity {index}")
    executions: list[bool] = []

    def record_execute(_conn, _cursor, statement, _parameters, _context, executemany):
        if statement.lstrip().startswith("INSERT INTO entity_embeddings"):
            executions.append(bool(executemany))

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", record_execute)
    try:
        stats = refresh_entity_embeddings(
            db_session,
            lambda texts: [[0.0] * 1024 for _ in texts],
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="person",
            model_version=MODEL_VERSION,
        )
    finally:
        event.remove(bind, "before_cursor_execute", record_execute)

    assert stats["embedded"] == 3
    assert executions == [False]


def test_refresh_repartitions_unchanged_wildcard_embedding_without_reembedding(
    db_session: Session, project: Project
) -> None:
    entity = _add_entity(db_session, project, "Acme Health")
    refresh_entity_embeddings(
        db_session,
        _embed_texts,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="*",
        model_version=MODEL_VERSION,
    )
    db_session.execute(
        text(
            "UPDATE entity_embeddings SET entity_type_name = '*' "
            "WHERE entity_id = :entity_id AND model_version = :model_version"
        ),
        {"entity_id": entity.id, "model_version": MODEL_VERSION},
    )

    encoder_calls = 0

    def fail_if_called(_: list[str]) -> list[list[float]]:
        nonlocal encoder_calls
        encoder_calls += 1
        raise AssertionError("unchanged vectors must not be recomputed")

    stats = refresh_entity_embeddings(
        db_session,
        fail_if_called,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        model_version=MODEL_VERSION,
    )

    stored_type = db_session.execute(
        text(
            "SELECT entity_type_name FROM entity_embeddings "
            "WHERE entity_id = :entity_id AND model_version = :model_version"
        ),
        {"entity_id": entity.id, "model_version": MODEL_VERSION},
    ).scalar_one()
    assert encoder_calls == 0
    assert stats["embedded"] == 0
    assert stats["skipped"] == 1
    assert stored_type == "person"


def test_blocking_respects_model_version_scope_and_cap(
    db_session: Session, project: Project
) -> None:
    for name in ("Mark Millbrook, M.D.", "Dr. M", "Acme Health"):
        _add_entity(db_session, project, name)
    refresh_entity_embeddings(
        db_session,
        _embed_texts,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        model_version=MODEL_VERSION,
    )

    # A different model version sees no vectors at all.
    other = embedding_blocked_candidate_pairs(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        model_version="encoder-other",
        safety_cap=5,
        max_distance=1.0,
        max_candidate_pairs=100,
    )
    assert other.pair_keys == []

    # A loose distance with cap 1 truncates deterministically.
    capped = embedding_blocked_candidate_pairs(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        model_version=MODEL_VERSION,
        safety_cap=5,
        max_distance=1.0,
        max_candidate_pairs=1,
    )
    assert len(capped.pair_keys) == 1
    assert capped.stats["candidate_pairs_truncated"] is True


def test_component_frontier_deduplicates_active_revision_members(
    db_session: Session,
    project: Project,
) -> None:
    keeper = _add_entity(db_session, project, "Kent State")
    retired = _add_entity(db_session, project, "Kent State Golden Flashes")
    neighbor = _add_entity(db_session, project, "Kent State Football")
    other = _add_entity(db_session, project, "Akron")
    vectors = {
        keeper.canonical_name: _vector(0.001),
        retired.canonical_name: _vector(0.002),
        neighbor.canonical_name: _vector(0.003),
        other.canonical_name: _vector(0.004),
    }
    refresh_entity_embeddings(
        db_session,
        lambda texts: [vectors[t.split(" | ")[0]] for t in texts],
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        model_version=MODEL_VERSION,
    )
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status="active",
    )
    db_session.add(revision)
    db_session.flush()
    db_session.add(
        EntityGraphRevisionMembership(
            tenant_id=project.tenant_id,
            project_id=project.id,
            revision_id=revision.id,
            canonical_entity_id=keeper.id,
            member_entity_id=retired.id,
            membership_status="merged",
        )
    )
    project.active_entity_graph_revision_id = revision.id
    db_session.add(project)
    db_session.flush()

    result = embedding_blocked_candidate_pairs(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        model_version=MODEL_VERSION,
        safety_cap=10,
        frontier_k=1,
        max_distance=0.5,
        max_candidate_pairs=100,
    )

    assert all(str(retired.id) not in pair_key for pair_key in result.pair_keys)
    # Three canonical components remain. One nearest neighbor per source
    # component produces a connected undirected union with two or three edges;
    # reciprocal nearest-neighbor choices collapse to the same pair key.
    assert 2 <= len(result.pair_keys) <= 3
    allowed_pairs = {
        ":".join(sorted([str(keeper.id), str(neighbor.id)])),
        ":".join(sorted([str(keeper.id), str(other.id)])),
        ":".join(sorted([str(neighbor.id), str(other.id)])),
    }
    assert set(result.pair_keys) <= allowed_pairs
    assert {entity_id for pair_key in result.pair_keys for entity_id in pair_key.split(":")} == {
        str(keeper.id),
        str(neighbor.id),
        str(other.id),
    }
    assert result.stats["same_component_neighbors_skipped"] >= 1

    frontier_result = embedding_blocked_candidate_pairs(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        model_version=MODEL_VERSION,
        safety_cap=10,
        frontier_k=1,
        source_frontier_entity_ids={keeper.id},
        max_distance=0.5,
        max_candidate_pairs=100,
    )
    assert frontier_result.pair_keys
    assert all(str(keeper.id) in pair_key for pair_key in frontier_result.pair_keys)
    assert frontier_result.stats["embedding_source_frontier_entities"] == 1


@pytest.mark.parametrize(
    ("decision_type", "query_type"),
    [("person", "*"), ("*", "person")],
)
def test_component_frontier_refills_after_existing_decision(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    decision_type: str,
    query_type: str,
) -> None:
    monkeypatch.setattr(embedding_blocking, "_EXISTING_DECISION_LOOKUP_BATCH_SIZE", 1)
    source = _add_entity(db_session, project, "Lucan Fennell")
    decided = _add_entity(db_session, project, "Lucan Fennel")
    fresh = _add_entity(db_session, project, "Lucan Fennell Coach")
    vectors = {
        source.canonical_name: _vector(0.001),
        decided.canonical_name: _vector(0.002),
        fresh.canonical_name: _vector(0.003),
    }
    refresh_entity_embeddings(
        db_session,
        lambda texts: [vectors[t.split(" | ")[0]] for t in texts],
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=query_type,
        model_version=MODEL_VERSION,
    )
    decided_pair = ":".join(sorted([str(source.id), str(decided.id)]))
    db_session.add(
        EntityResolutionDecision(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name=decision_type,
            pair_key=decided_pair,
            source_entity_id=source.id,
            candidate_entity_id=decided.id,
            source_kind="test",
            evidence_label="test",
            evidence_value="already decided",
            status=RESOLUTION_DECISION_REJECTED,
            protected=True,
        )
    )
    db_session.flush()

    executed_statements: list[str] = []

    def record_execute(_conn, _cursor, statement, _parameters, _context, _executemany):
        executed_statements.append(statement)

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", record_execute)
    try:
        result = embedding_blocked_candidate_pairs(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name=query_type,
            model_version=MODEL_VERSION,
            safety_cap=10,
            frontier_k=1,
            exclude_existing_decisions=True,
            max_distance=0.5,
            max_candidate_pairs=100,
        )
    finally:
        event.remove(bind, "before_cursor_execute", record_execute)

    fresh_pair = ":".join(sorted([str(source.id), str(fresh.id)]))
    assert decided_pair not in result.pair_keys
    assert fresh_pair in result.pair_keys
    assert result.stats["existing_decision_neighbors_skipped"] >= 1
    decision_lookup_statements = [
        statement for statement in executed_statements if "SELECT decision.pair_key" in statement
    ]
    assert len(decision_lookup_statements) >= 2
    assert all("CREATE TEMPORARY TABLE" not in statement for statement in executed_statements)


def test_component_frontier_reconsiders_proposed_decision(
    db_session: Session,
    project: Project,
) -> None:
    left = _add_entity(db_session, project, "St Mary Parish")
    right = _add_entity(db_session, project, "Saint Mary Parish")
    refresh_entity_embeddings(
        db_session,
        lambda texts: [_vector(0.01 + index * 0.001) for index, _ in enumerate(texts)],
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        model_version=MODEL_VERSION,
    )
    pair_key = ":".join(sorted([str(left.id), str(right.id)]))
    db_session.add(
        EntityResolutionDecision(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="person",
            pair_key=pair_key,
            source_entity_id=left.id,
            candidate_entity_id=right.id,
            source_kind="test",
            evidence_label="test",
            evidence_value="needs adjudication",
        )
    )
    db_session.flush()

    result = embedding_blocked_candidate_pairs(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        model_version=MODEL_VERSION,
        safety_cap=10,
        frontier_k=1,
        exclude_existing_decisions=True,
        max_distance=0.5,
        max_candidate_pairs=100,
    )

    assert pair_key in result.pair_keys


def test_component_frontier_reconsiders_a_pair_only_when_the_policy_changed(
    db_session: Session,
    project: Project,
) -> None:
    """An automated rejection is terminal under its own POLICY, not its own row.

    The rule is that a contract edit must be able to revisit a pair already
    scored. That was implemented as an id comparison, so a superseded version
    carrying identical policy also revisited it -- and since every branch
    authors its own contract for the type, every branch rescored the whole
    frontier to reach the same verdicts. Both halves are pinned here: a version
    bump alone changes nothing and reuses, an edited gate reconsiders.
    """

    left = _add_entity(db_session, project, "Fernwell Farms USA")
    right = _add_entity(db_session, project, "Fernwell Farms USA - Greenville")
    refresh_entity_embeddings(
        db_session,
        lambda texts: [_vector(0.01 + index * 0.001) for index, _ in enumerate(texts)],
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        model_version=MODEL_VERSION,
    )
    scoring, restated, edited = (
        EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="person",
            version=version,
            enabled=version == 3,
            strategy="probabilistic_auto",
            # Only the third differs in anything the adjudicator reads.
            auto_apply_confidence=0.9 if version == 3 else 0.0,
        )
        for version in (1, 2, 3)
    )
    db_session.add_all([scoring, restated, edited])
    db_session.flush()
    source_run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=scoring.id,
        contract_version=1,
        entity_type_name="person",
        status="completed",
    )
    db_session.add(source_run)
    db_session.flush()
    pair_key = ":".join(sorted([str(left.id), str(right.id)]))
    db_session.add(
        EntityResolutionDecision(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="person",
            pair_key=pair_key,
            source_entity_id=left.id,
            candidate_entity_id=right.id,
            source_kind="cannot_link",
            evidence_label="distinct",
            evidence_value="Configured properties conflict: city.",
            status=RESOLUTION_DECISION_REJECTED,
            protected=True,
            resolution_run_id=source_run.id,
            resolution_disposition="auto_applied",
        )
    )
    db_session.flush()

    def _frontier(contract: EntityResolutionContract) -> set[str]:
        return embedding_blocked_candidate_pairs(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="person",
            contract_id=contract.id,
            model_version=MODEL_VERSION,
            safety_cap=10,
            frontier_k=1,
            exclude_existing_decisions=True,
            max_distance=0.5,
            max_candidate_pairs=100,
        ).pair_keys

    assert pair_key not in _frontier(scoring)
    assert pair_key not in _frontier(restated)
    assert pair_key in _frontier(edited)


def test_ann_reports_and_warns_on_embedding_coverage_gap(
    db_session: Session, project: Project, caplog
) -> None:
    # Embed three entities, then add a fourth WITHOUT refreshing it (the
    # real-world case: new entities ingested but embeddings not refreshed).
    # The ANN lane must report the gap and warn, not silently drop it.
    for name in ("Mark Millbrook, M.D.", "Dr. M", "Acme Health"):
        _add_entity(db_session, project, name)
    refresh_entity_embeddings(
        db_session,
        _embed_texts,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        model_version=MODEL_VERSION,
    )
    _add_entity(db_session, project, "Uncovered University")  # never embedded

    import logging

    with caplog.at_level(logging.WARNING):
        result = embedding_blocked_candidate_pairs(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="person",
            model_version=MODEL_VERSION,
            safety_cap=5,
            max_distance=1.0,
            max_candidate_pairs=100,
        )

    assert result.stats["ann_total_entities"] == 4
    assert result.stats["ann_embedded_entities"] == 3
    assert any("blind to 1 of 4" in r.message for r in caplog.records)


def test_render_is_stable_and_redacts_internal_properties(
    db_session: Session, project: Project
) -> None:
    entity = _add_entity(db_session, project, "Mark Millbrook, M.D.")
    entity.aliases = ["Dr. M", "Dr. Mark"]
    entity.properties = {"specialty": "orthopedics", "__lodge_policy__": "secret"}

    rendered = render_entity_for_embedding(entity)

    assert rendered.startswith("Mark Millbrook, M.D. | person | Dr. M, Dr. Mark")
    assert "specialty=orthopedics" in rendered
    assert "__lodge_policy__" not in rendered
    assert rendered == render_entity_for_embedding(entity)


def test_embedding_candidate_result_pairs_and_skip_modes(
    db_session: Session, project: Project
) -> None:
    from types import SimpleNamespace

    from backend.modules.ontology.identity_resolution.candidates.candidates import (
        _embedding_candidate_result,
    )

    keeper = _add_entity(db_session, project, "Mark Millbrook, M.D.")
    pseudonym = _add_entity(db_session, project, "Dr. M")
    refresh_entity_embeddings(
        db_session,
        _embed_texts,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        model_version=MODEL_VERSION,
    )
    run = SimpleNamespace(tenant_id=project.tenant_id, project_id=project.id)
    contract = SimpleNamespace(id=uuid4(), version=1, entity_type_name="person")

    embedded = _embedding_candidate_result(
        db_session,
        run=run,
        contract=contract,
        settings={
            "blocking_rules": ["canonical_name_normalized", "embedding_ann"],
            "embedding_model_version": MODEL_VERSION,
            "embedding_top_k": 5,
            "embedding_max_distance": 0.05,
        },
    )

    expected_pair = ":".join(sorted([str(keeper.id), str(pseudonym.id)]))
    assert embedded is not None
    assert embedded.pair_keys == [expected_pair]

    disabled = _embedding_candidate_result(
        db_session,
        run=run,
        contract=contract,
        settings={"blocking_rules": ["canonical_name_normalized"]},
    )
    assert disabled is None

    skipped = _embedding_candidate_result(
        db_session,
        run=run,
        contract=contract,
        settings={"blocking_rules": ["embedding_ann"]},
    )
    assert skipped is not None
    assert skipped.pair_keys == []
    assert skipped.stats["embedding_blocking_skipped"] == "missing embedding_model_version"


def test_distance_is_primary_and_saturation_is_flagged(
    db_session: Session, project: Project
) -> None:
    # A tight cluster of 4 near-identical vectors; with safety_cap below
    # the cluster size, the cap binds within the distance threshold, so
    # the entities must be reported saturated (not silently truncated to
    # a hidden recall hole).
    from backend.modules.ontology.identity_resolution.candidates.embedding_blocking import (
        EMBEDDING_DIMENSION,
    )

    def cluster_vec(seed: float) -> list[float]:
        v = [0.0] * EMBEDDING_DIMENSION
        v[0] = 1.0
        v[1] = seed
        return v

    names = ["A Corp", "A Corporation", "A Co", "A Co."]
    vecs = {n: cluster_vec(0.001 * i) for i, n in enumerate(names)}

    for n in names:
        _add_entity(db_session, project, n)
    refresh_entity_embeddings(
        db_session,
        lambda texts: [vecs[t.split(" | ")[0]] for t in texts],
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        model_version=MODEL_VERSION,
    )

    # safety_cap=2 but each entity has 3 within-distance neighbors.
    blocked = embedding_blocked_candidate_pairs(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        model_version=MODEL_VERSION,
        safety_cap=2,
        max_distance=0.5,
        max_candidate_pairs=1000,
    )
    assert blocked.stats["saturated_entities"] == 4  # every entity hit the cap
    # Distance still defines membership: pairs are emitted, just capped per
    # entity; the saturation count is the visible signal, not a silent drop.
    assert blocked.stats["candidate_pairs"] > 0

    # With safety_cap above the cluster size, nothing saturates.
    unsaturated = embedding_blocked_candidate_pairs(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        model_version=MODEL_VERSION,
        safety_cap=10,
        max_distance=0.5,
        max_candidate_pairs=1000,
    )
    assert unsaturated.stats["saturated_entities"] == 0


def test_ann_does_not_materialize_neighbors_outside_distance_bound(
    db_session: Session, project: Project
) -> None:
    def vector(first: float, second: float) -> list[float]:
        value = [0.0] * EMBEDDING_DIMENSION
        value[0] = first
        value[1] = second
        return value

    vectors = {
        "Source": vector(1.0, 0.0),
        "Near": vector(1.0, 0.01),
        "Far": vector(0.0, 1.0),
    }
    for name in vectors:
        _add_entity(db_session, project, name)
    refresh_entity_embeddings(
        db_session,
        lambda texts: [vectors[text.split(" | ")[0]] for text in texts],
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        model_version=MODEL_VERSION,
    )

    result = embedding_blocked_candidate_pairs(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        model_version=MODEL_VERSION,
        safety_cap=10,
        max_distance=0.1,
        max_candidate_pairs=100,
    )

    assert result.stats["candidate_pairs"] == 1
    assert result.stats["raw_neighbors_considered"] == 2
    assert result.stats["within_distance_neighbors"] == 2
