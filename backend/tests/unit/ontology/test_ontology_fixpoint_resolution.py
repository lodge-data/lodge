"""Fixpoint resolution: iterate bounded passes to completion."""

from __future__ import annotations

from sqlmodel import Session, col, select

from backend.models.knowledge.identity_resolution import (
    EntityGraphRevision,
    EntityResolutionContract,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.active_revision_access import active_entity_graph_revision
from backend.modules.ontology.identity_resolution.fixpoint import resolve_to_fixpoint
from backend.modules.ontology.identity_resolution.runs.runs import run_contract_resolution
from backend.modules.ontology.stress_fixture import (
    STRESS_AUTHOR,
    OntologyStressFixtureConfig,
    create_ontology_stress_fixture,
)
from backend.modules.permissions.data_access import resolution_authority


def _seed(db_session: Session, project: Project) -> None:
    create_ontology_stress_fixture(
        db_session,
        config=OntologyStressFixtureConfig(
            project_id=project.id,
            batch_tag="unit-fixpoint",
            author_groups=6,
            author_duplicates=2,
            publication_groups=1,
            publication_duplicates=2,
            institution_groups=1,
            institution_duplicates=2,
            relationships=0,
            derived_mentions=0,
            same_name_author_groups=0,
            pseudonym_author_groups=3,
        ),
    )


def _author_contract(db_session: Session, project: Project) -> EntityResolutionContract:
    return db_session.exec(
        select(EntityResolutionContract)
        .where(col(EntityResolutionContract.project_id) == project.id)
        .where(col(EntityResolutionContract.entity_type_name) == STRESS_AUTHOR)
        .where(col(EntityResolutionContract.enabled).is_(True))
    ).one()


def test_fixpoint_converges_and_reports_complete(db_session: Session, project: Project) -> None:
    _seed(db_session, project)

    result = resolve_to_fixpoint(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=STRESS_AUTHOR,
    )

    assert result.converged is True
    assert result.total_auto_merges > 0  # the fixture has real duplicates
    # The final pass is the one that merged nothing -> fixpoint reached.
    assert result.passes[-1].auto_merges == 0
    # With the default cap the fixture fits in one pass, so no region was
    # truncated or saturated -> the fixpoint is provably complete.
    assert result.complete is True


def _revision_count(db_session: Session, project: Project) -> int:
    return len(
        db_session.exec(
            select(col(EntityGraphRevision.id)).where(
                col(EntityGraphRevision.project_id) == project.id
            )
        ).all()
    )


def _drift_active_revision(db_session: Session, project: Project) -> None:
    """Make the active revision's stored membership count disagree with the graph.

    Production drifts this way when entities land after the last activation.
    """

    revision = active_entity_graph_revision(db_session, project_id=project.id)
    assert revision is not None
    stored = int((revision.metadata_json or {})["membership_count"])
    revision.metadata_json = {**dict(revision.metadata_json or {}), "membership_count": stored - 1}
    db_session.add(revision)
    db_session.flush()


def test_fixpoint_compiles_no_revision_for_membership_drift_alone(
    db_session: Session, project: Project
) -> None:
    """A drift-only refresh is never activated by a pass, so it is not compiled.

    On 2026-11-16 every resolution pass of one project compiled such a
    revision and none was activated: over 500 inactive revisions piled up.
    """

    _seed(db_session, project)
    first = resolve_to_fixpoint(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=STRESS_AUTHOR,
    )
    assert first.total_auto_merges > 0
    _drift_active_revision(db_session, project)
    revisions_before = _revision_count(db_session, project)

    again = resolve_to_fixpoint(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=STRESS_AUTHOR,
    )

    assert again.total_auto_merges == 0
    assert _revision_count(db_session, project) == revisions_before

    # A single-shot caller that activates what it gets still receives the
    # repair revision, so the drift is detected and only the fixpoint skips it.
    repair = run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=STRESS_AUTHOR,
    )
    assert repair.graph_revision is not None
    assert (repair.run.metadata_json or {})["graph_revision_refresh_reason"] == (
        "active_read_model_membership_count_changed"
    )


def test_fixpoint_iterates_under_truncation_and_withholds_complete(monkeypatch) -> None:
    """Controller logic: when a capped probabilistic pass truncates, the
    fixpoint must keep iterating until merges stop, and must NOT report
    `complete` because a region was truncated. Scripted to exercise the
    loop precisely (the stress fixture merges via hard identifiers, which
    bypass the candidate cap, so it can't truncate)."""

    import uuid
    from types import SimpleNamespace

    import backend.modules.ontology.identity_resolution.fixpoint as fp

    # pass 1: merges + truncated; pass 2: merges, clean; pass 3: nothing.
    scripted = [
        {"auto_merge": 4, "candidate_pairs_truncated": True, "saturated_entities": 2},
        {"auto_merge": 2, "candidate_pairs_truncated": False, "saturated_entities": 0},
        {"auto_merge": 0, "candidate_pairs_truncated": False, "saturated_entities": 0},
    ]
    calls = {"runs": 0, "activations": 0}

    def fake_run(session, **kwargs):
        counts = scripted[calls["runs"]]
        calls["runs"] += 1
        revision = SimpleNamespace(id=uuid.uuid4())
        return SimpleNamespace(
            run=SimpleNamespace(counts=counts, id=uuid.uuid4()),
            candidates=[],
            graph_revision=revision,
        )

    progress = SimpleNamespace(begin_pass=lambda *args, **kwargs: None)

    def fake_activate(session, **kwargs):
        calls["activations"] += 1
        # Activation rewrites the entities table in batches; the pass's own
        # reporter must ride along so those batches are visible and cancellable.
        assert kwargs["run_progress"] is progress
        return SimpleNamespace(id=kwargs.get("revision_id"))

    monkeypatch.setattr(fp, "run_contract_resolution", fake_run)
    monkeypatch.setattr(resolution_authority, "resolution_rules", lambda *_: [])
    monkeypatch.setattr(fp, "activate_entity_graph_revision", fake_activate)

    result = fp.resolve_to_fixpoint(
        object(),
        tenant_id=None,
        project_id=uuid.uuid4(),
        entity_type_name="person",
        progress=progress,
    )

    # The final pass itself was clean even though an earlier pass truncated.
    assert result.converged is True
    assert result.frontier_exhausted is True
    assert result.pass_count == 3
    assert result.total_auto_merges == 6
    assert calls["activations"] == 2  # only the two merging passes activate
    # A pass truncated -> the fixpoint is NOT provably complete; the
    # controller reports that honestly rather than claiming done.
    assert result.complete is False
    assert result.passes[0].saturated_entities == 2


def test_fixpoint_escalates_reservoir_on_saturation_then_completes(monkeypatch) -> None:
    """A saturated (not truncated) region grows the ANN reservoir across passes;
    once saturation clears the fixpoint is provably complete despite the early
    transient saturation."""

    import uuid
    from types import SimpleNamespace

    import backend.modules.ontology.identity_resolution.fixpoint as fp

    # saturated while merging, saturated again, then clean with no merges.
    scripted = [
        {"auto_merge": 5, "candidate_pairs_truncated": False, "saturated_entities": 9},
        {"auto_merge": 3, "candidate_pairs_truncated": False, "saturated_entities": 4},
        {"auto_merge": 0, "candidate_pairs_truncated": False, "saturated_entities": 0},
    ]
    seen_multipliers: list[int] = []
    calls = {"runs": 0}

    def fake_run(session, *, embedding_safety_cap_multiplier=1, **kwargs):
        seen_multipliers.append(embedding_safety_cap_multiplier)
        counts = scripted[calls["runs"]]
        calls["runs"] += 1
        return SimpleNamespace(
            run=SimpleNamespace(counts=counts, id=uuid.uuid4()),
            candidates=[],
            graph_revision=SimpleNamespace(id=uuid.uuid4()),
        )

    monkeypatch.setattr(fp, "run_contract_resolution", fake_run)
    monkeypatch.setattr(resolution_authority, "resolution_rules", lambda *_: [])
    monkeypatch.setattr(fp, "activate_entity_graph_revision", lambda *a, **k: None)

    result = fp.resolve_to_fixpoint(
        object(), tenant_id=None, project_id=uuid.uuid4(), entity_type_name="person"
    )

    assert result.converged is True
    assert result.frontier_exhausted is True
    # Pass 1 uses the calibrated base; a saturated pass escalates the next.
    assert seen_multipliers[0] == 1
    assert seen_multipliers[1] > seen_multipliers[0]
    assert result.passes[1].reservoir_multiplier == seen_multipliers[1]
    # Transient saturation cleared by the final pass + no truncation -> complete.
    assert result.complete is True


def test_fixpoint_resume_continues_pass_number_and_reservoir(monkeypatch) -> None:
    import uuid
    from types import SimpleNamespace

    import backend.modules.ontology.identity_resolution.fixpoint as fp

    seen: list[int] = []

    def fake_run(session, *, embedding_safety_cap_multiplier=1, **kwargs):
        seen.append(embedding_safety_cap_multiplier)
        return SimpleNamespace(
            run=SimpleNamespace(
                counts={
                    "auto_merge": 0,
                    "candidate_pairs_truncated": False,
                    "saturated_entities": 0,
                },
                id=uuid.uuid4(),
            ),
            candidates=[],
            graph_revision=SimpleNamespace(id=uuid.uuid4()),
        )

    monkeypatch.setattr(fp, "run_contract_resolution", fake_run)
    monkeypatch.setattr(resolution_authority, "resolution_rules", lambda *_: [])
    monkeypatch.setattr(fp, "activate_entity_graph_revision", lambda *a, **k: None)

    result = fp.resolve_to_fixpoint(
        object(),
        tenant_id=None,
        project_id=uuid.uuid4(),
        entity_type_name="person",
        pass_number_offset=2,
        initial_reservoir_multiplier=16,
    )

    assert result.passes[0].pass_number == 3
    assert result.passes[0].reservoir_multiplier == 16
    assert seen == [16]


def test_fixpoint_forwards_durable_session_factory(monkeypatch) -> None:
    import uuid
    from types import SimpleNamespace

    import backend.modules.ontology.identity_resolution.fixpoint as fp

    durable_session_factory = object()
    seen: list[object] = []

    def fake_run(session, **kwargs):
        seen.append(kwargs["durable_session_factory"])
        return SimpleNamespace(
            run=SimpleNamespace(
                counts={
                    "auto_merge": 0,
                    "candidate_pairs_truncated": False,
                    "saturated_entities": 0,
                },
                id=uuid.uuid4(),
            ),
            candidates=[],
            graph_revision=None,
        )

    monkeypatch.setattr(fp, "run_contract_resolution", fake_run)

    fp.resolve_to_fixpoint(
        object(),
        tenant_id=None,
        project_id=uuid.uuid4(),
        entity_type_name="person",
        durable_session_factory=durable_session_factory,
    )

    assert seen == [durable_session_factory]


def test_fixpoint_persistent_saturation_caps_reservoir_and_withholds_complete(
    monkeypatch,
) -> None:
    """When saturation never clears, the reservoir escalates to its ceiling
    multiplier, the loop still converges (bounded), and the run is reported
    incomplete."""

    import uuid
    from types import SimpleNamespace

    import backend.modules.ontology.identity_resolution.fixpoint as fp

    counts = {"auto_merge": 0, "candidate_pairs_truncated": False, "saturated_entities": 50}
    seen: list[int] = []

    def fake_run(session, *, embedding_safety_cap_multiplier=1, **kwargs):
        seen.append(embedding_safety_cap_multiplier)
        return SimpleNamespace(
            run=SimpleNamespace(counts=counts, id=uuid.uuid4()),
            candidates=[],
            graph_revision=SimpleNamespace(id=uuid.uuid4()),
        )

    monkeypatch.setattr(fp, "run_contract_resolution", fake_run)
    monkeypatch.setattr(resolution_authority, "resolution_rules", lambda *_: [])
    monkeypatch.setattr(fp, "activate_entity_graph_revision", lambda *a, **k: None)

    result = fp.resolve_to_fixpoint(
        object(), tenant_id=None, project_id=uuid.uuid4(), entity_type_name="person"
    )

    assert result.converged is True
    assert result.frontier_exhausted is False
    # Reservoir escalated geometrically until it hit the ceiling multiplier.
    assert seen[-1] == fp._MAX_RESERVOIR_MULTIPLIER
    assert max(seen) == fp._MAX_RESERVOIR_MULTIPLIER
    # Saturation persisted at the fixpoint -> not provably complete.
    assert result.complete is False


def test_fixpoint_honors_configured_reservoir_ceiling(monkeypatch) -> None:
    import uuid
    from types import SimpleNamespace

    import backend.modules.ontology.identity_resolution.fixpoint as fp

    seen: list[int] = []

    def fake_run(session, *, embedding_safety_cap_multiplier=1, **kwargs):
        seen.append(embedding_safety_cap_multiplier)
        return SimpleNamespace(
            run=SimpleNamespace(
                counts={
                    "auto_merge": 0,
                    "candidate_pairs_truncated": False,
                    "saturated_entities": 50,
                    "embedding_safety_cap": 64,
                    "embedding_reservoir_ceiling": 64,
                },
                id=uuid.uuid4(),
            ),
            candidates=[],
            graph_revision=SimpleNamespace(id=uuid.uuid4()),
        )

    monkeypatch.setattr(fp, "run_contract_resolution", fake_run)
    monkeypatch.setattr(resolution_authority, "resolution_rules", lambda *_: [])
    monkeypatch.setattr(fp, "activate_entity_graph_revision", lambda *a, **k: None)

    result = fp.resolve_to_fixpoint(
        object(), tenant_id=None, project_id=uuid.uuid4(), entity_type_name="person"
    )

    assert seen == [1]
    assert result.converged is True
    assert result.frontier_exhausted is False
    assert result.complete is False


def test_fixpoint_aggregates_three_bands_and_run_ids(monkeypatch) -> None:
    """The fixpoint controller aggregates all three cascade bands (auto_merge,
    review, cannot_link) across passes and records each pass's resolver run id +
    activated revision id, so the asset can surface the full 3-band summary +
    provenance for the dashboard."""

    import uuid
    from types import SimpleNamespace

    import backend.modules.ontology.identity_resolution.fixpoint as fp

    # pass 1: merges + review + cannot_link bands; pass 2: terminal non-merge
    # decisions; pass 3: nothing (converge).
    scripted = [
        {"auto_merge": 3, "review_total": 5, "cannot_link": 2, "saturated_entities": 0},
        {
            "candidates_generated": 4,
            "auto_merge": 0,
            "review_total": 1,
            "cannot_link": 4,
            "saturated_entities": 0,
        },
        {"auto_merge": 0, "review_total": 0, "cannot_link": 0, "saturated_entities": 0},
    ]
    run_ids = [uuid.uuid4(), uuid.uuid4(), uuid.uuid4()]
    revision_ids = [uuid.uuid4(), uuid.uuid4(), uuid.uuid4()]
    calls = {"runs": 0}

    def fake_run(session, **kwargs):
        i = calls["runs"]
        calls["runs"] += 1
        return SimpleNamespace(
            run=SimpleNamespace(counts=scripted[i], id=run_ids[i]),
            candidates=[],
            graph_revision=SimpleNamespace(id=revision_ids[i]),
        )

    monkeypatch.setattr(fp, "run_contract_resolution", fake_run)
    monkeypatch.setattr(resolution_authority, "resolution_rules", lambda *_: [])
    monkeypatch.setattr(fp, "activate_entity_graph_revision", lambda *a, **k: None)

    result = fp.resolve_to_fixpoint(
        object(), tenant_id=None, project_id=uuid.uuid4(), entity_type_name="person"
    )

    assert result.converged is True
    assert result.pass_count == 3
    # Bands aggregate across BOTH passes (review/cannot_link accumulate even on the
    # zero-merge converging pass).
    assert result.total_auto_merges == 3
    assert result.total_review == 6
    assert result.total_cannot_link == 6
    # Each pass records its resolver run id; the merging pass also records its
    # activated revision.
    assert [p.run_id for p in result.passes] == run_ids
    assert result.passes[0].revision_id == revision_ids[0]
    assert result.passes[0].review == 5
    assert result.passes[0].cannot_link == 2


def test_fixpoint_stops_on_review_only_pass(monkeypatch) -> None:
    """Unchanged review candidates remain visible without causing an infinite cycle."""

    import uuid
    from types import SimpleNamespace

    import backend.modules.ontology.identity_resolution.fixpoint as fp

    calls = 0

    def fake_run(session, **kwargs):
        nonlocal calls
        calls += 1
        return SimpleNamespace(
            run=SimpleNamespace(
                counts={"candidates_generated": 2, "review_total": 2},
                id=uuid.uuid4(),
            ),
            candidates=[],
            graph_revision=None,
        )

    monkeypatch.setattr(fp, "run_contract_resolution", fake_run)

    result = fp.resolve_to_fixpoint(
        object(), tenant_id=None, project_id=uuid.uuid4(), entity_type_name="person"
    )

    assert result.converged is True
    assert result.pass_count == 1
    assert result.remaining_review == 2
    assert calls == 1


def test_fixpoint_stops_when_activation_gate_withholds_auto_merges(monkeypatch) -> None:
    """Withheld merge proposals are not fixpoint progress."""

    import uuid
    from types import SimpleNamespace

    import backend.modules.ontology.identity_resolution.fixpoint as fp

    calls = 0

    def fake_run(session, **kwargs):
        nonlocal calls
        calls += 1
        return SimpleNamespace(
            run=SimpleNamespace(
                counts={
                    "candidates_generated": 12,
                    "auto_merge": 12,
                    "graph_changing_decisions": 0,
                    "activation_gate_blocked": True,
                },
                metadata_json={},
                id=uuid.uuid4(),
            ),
            candidates=[],
            graph_revision=None,
        )

    monkeypatch.setattr(fp, "run_contract_resolution", fake_run)

    result = fp.resolve_to_fixpoint(
        object(), tenant_id=None, project_id=uuid.uuid4(), entity_type_name="facility"
    )

    assert calls == 1
    assert result.converged is True
    assert result.complete is False
    assert result.total_auto_merges == 12
    assert result.total_applied_auto_merges == 0
    assert result.passes[0].activation_gate_blocked is True


def test_fixpoint_stops_when_specialization_prediction_is_already_applied(monkeypatch) -> None:
    """An existing specialization relationship is not fresh frontier progress."""

    import uuid
    from types import SimpleNamespace

    import backend.modules.ontology.identity_resolution.fixpoint as fp

    calls = 0

    def fake_run(session, **kwargs):
        nonlocal calls
        calls += 1
        return SimpleNamespace(
            run=SimpleNamespace(
                counts={"candidates_generated": 1, "specialization": 1},
                metadata_json={"specialization_apply": {"specialization_relationships_created": 0}},
                id=uuid.uuid4(),
            ),
            candidates=[],
            graph_revision=None,
        )

    monkeypatch.setattr(fp, "run_contract_resolution", fake_run)

    result = fp.resolve_to_fixpoint(
        object(), tenant_id=None, project_id=uuid.uuid4(), entity_type_name="*"
    )

    assert result.converged is True
    assert result.pass_count == 1
    assert result.total_specialization == 1
    assert calls == 1


def test_fixpoint_continues_when_non_merge_decisions_consume_fresh_frontier(
    monkeypatch,
) -> None:
    """Distinct/specialization decisions reveal new ANN neighbors without a merge."""

    import uuid
    from types import SimpleNamespace

    import backend.modules.ontology.identity_resolution.fixpoint as fp

    scripted = [
        {"candidates_generated": 5, "auto_merge": 0, "cannot_link": 5},
        {"candidates_generated": 0, "auto_merge": 0, "cannot_link": 0},
    ]
    calls = 0

    def fake_run(session, **kwargs):
        nonlocal calls
        counts = scripted[calls]
        calls += 1
        return SimpleNamespace(
            run=SimpleNamespace(counts=counts, id=uuid.uuid4()),
            candidates=[],
            graph_revision=None,
        )

    monkeypatch.setattr(fp, "run_contract_resolution", fake_run)

    result = fp.resolve_to_fixpoint(
        object(), tenant_id=None, project_id=uuid.uuid4(), entity_type_name="person"
    )

    assert result.converged is True
    assert result.pass_count == 2
    assert result.total_cannot_link == 5


def test_fixpoint_limits_followup_ann_to_previous_decision_frontier(monkeypatch) -> None:
    import uuid
    from types import SimpleNamespace

    import backend.modules.ontology.identity_resolution.fixpoint as fp

    initial_frontier = {uuid.uuid4()}
    next_frontier = {uuid.uuid4(), uuid.uuid4()}
    seen_frontiers: list[set[uuid.UUID] | None] = []
    seen_sql_blocking: list[bool] = []

    def fake_run(
        session,
        *,
        embedding_frontier_entity_ids=None,
        include_sql_blocking=True,
        **kwargs,
    ):
        seen_frontiers.append(embedding_frontier_entity_ids)
        seen_sql_blocking.append(include_sql_blocking)
        pass_number = len(seen_frontiers)
        return SimpleNamespace(
            run=SimpleNamespace(
                counts=(
                    {"candidates_generated": 1, "cannot_link": 1}
                    if pass_number == 1
                    else {"candidates_generated": 0}
                ),
                id=uuid.uuid4(),
            ),
            candidates=[],
            graph_revision=None,
            frontier_entity_ids=next_frontier if pass_number == 1 else set(),
        )

    monkeypatch.setattr(fp, "run_contract_resolution", fake_run)

    result = fp.resolve_to_fixpoint(
        object(),
        tenant_id=None,
        project_id=uuid.uuid4(),
        entity_type_name="person",
        initial_embedding_frontier_entity_ids=initial_frontier,
    )

    assert result.converged is True
    assert seen_frontiers == [initial_frontier, next_frontier]
    assert seen_sql_blocking == [True, False]


def test_fixpoint_reruns_sql_after_graph_change_or_sql_truncation(monkeypatch) -> None:
    import uuid
    from types import SimpleNamespace

    import backend.modules.ontology.identity_resolution.fixpoint as fp

    for first_counts in (
        {
            "candidates_generated": 1,
            "revision_application_decisions": 1,
        },
        {
            "candidates_generated": 1,
            "cannot_link": 1,
            "candidate_pairs_truncated": True,
            "sql_blocking_truncated": True,
        },
    ):
        seen_sql_blocking: list[bool] = []

        def fake_run(session, *, include_sql_blocking=True, **kwargs):
            seen_sql_blocking.append(include_sql_blocking)
            return SimpleNamespace(
                run=SimpleNamespace(
                    counts=(first_counts if len(seen_sql_blocking) == 1 else {}),
                    id=uuid.uuid4(),
                ),
                candidates=[],
                graph_revision=None,
                frontier_entity_ids={uuid.uuid4()} if len(seen_sql_blocking) == 1 else set(),
            )

        monkeypatch.setattr(fp, "run_contract_resolution", fake_run)

        result = fp.resolve_to_fixpoint(
            object(), tenant_id=None, project_id=uuid.uuid4(), entity_type_name="person"
        )

        assert result.converged is True
        assert seen_sql_blocking == [True, True]
