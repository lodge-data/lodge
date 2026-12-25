"""Entity graph revision creation and activation."""

from __future__ import annotations

import uuid
from time import perf_counter

from sqlmodel import Session, col, select

from backend.core.network.projections import invalidate_network_graph_projection_cache
from backend.core.ontology.branch_scope import exact_branch_scope_clause
from backend.models.base import utcnow
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    GRAPH_REVISION_INACTIVE,
    EntityGraphRevision,
    EntityResolutionCandidate,
)
from backend.models.projects.projects import Project
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.ontology.active_revision_access import (
    active_entity_graph_revision_pointer,
    set_active_entity_graph_revision_pointer,
)
from backend.modules.ontology.fact_parity import (
    assert_fact_parity_since,
    snapshot_entity_facts,
)
from backend.modules.ontology.identity_resolution.revisions import revision_survivor_preflight
from backend.modules.ontology.identity_resolution.revisions.revision_checkpoint import (
    CHECKPOINT_SOURCE_KIND,
    checkpoint_if_chain_is_deep,
)
from backend.modules.ontology.identity_resolution.revisions.revision_decision_evidence import (
    stale_hard_identifier_decision_count,
)
from backend.modules.ontology.identity_resolution.revisions.revision_decision_parent_edges import (
    mask_retracted_parent_memberships,
)
from backend.modules.ontology.identity_resolution.revisions.revision_decisions import (
    _apply_accepted_decision_memberships,
)
from backend.modules.ontology.identity_resolution.revisions.revision_effective_store import (
    persist_effective_memberships,
)
from backend.modules.ontology.identity_resolution.revisions.revision_helpers import (
    _next_revision_number,
    _revision_manifest,
    lock_entity_graph_revision_project,
)
from backend.modules.ontology.identity_resolution.revisions.revision_lifecycle import (
    activation_is_noop,
    assert_revision_evidence_fresh,
    revision_manifest_source_run_ids,
)
from backend.modules.ontology.identity_resolution.revisions.revision_memberships import (
    _entity_graph_revision_signature,
    _revision_membership_count,
    current_effective_revision_membership_count,
)
from backend.modules.ontology.identity_resolution.revisions.revision_read_model import (
    ActivationRunProgress,
    changed_membership_entity_ids,
    drop_read_model_temp_tables,
    mark_read_model_pending,
    stage_read_model_membership_tables,
)
from backend.modules.ontology.identity_resolution.revisions.revision_read_model_apply import (
    apply_read_model,
)
from backend.modules.ontology.identity_resolution.revisions.revision_settle import (
    settle_revision_memberships,
)
from backend.modules.ontology.identity_resolution.revisions.revision_switch import (
    deactivate_revisions,
    mark_revision_active,
)
from backend.modules.ontology.identity_resolution.types import (
    ENTITY_GRAPH_REVISION_ACTIVATED_EVENT,
    IdentityResolutionError,
)
from backend.modules.ontology.operation_progress import (
    OperationProgressReporter,
    ProgressReportingTimings,
)
from backend.modules.ontology.relationship_integrity import SelfLoopMergeHoldback
from backend.modules.ontology.relationship_revision_integrity import (
    assert_relationship_revision_integrity,
    hold_back_revision_self_loop_merges,
    suppress_revision_branch_duplicate_self_loop_relationships,
    suppress_revision_specialization_self_loop_relationships,
)


def ensure_baseline_entity_graph_revision(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    actor_id: uuid.UUID | None = None,
) -> EntityGraphRevision:
    lock_entity_graph_revision_project(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
    )
    project = session.get(Project, project_id)
    if project is None:
        raise IdentityResolutionError("project not found")
    # The selected scope's pointer: a branch's own head, else Main's, which a
    # branch's first revision then descends from.
    pointer = active_entity_graph_revision_pointer(session, project_id=project_id)
    if pointer is not None:
        revision = session.get(EntityGraphRevision, pointer)
        if revision is not None:
            return revision

    # The pointer is a cache, and it can name a row this scope cannot see
    # (before branch pointers, a branch run stamped its revision id on Main's
    # project row). `session.get` then returns None and we would fall through
    # to mint a "first" active revision for a scope that already has one --
    # which is what uq_entity_graph_revision_one_active exists to stop. On the
    # archive project that made every Main run die at the compile step.
    #
    # So the table is the truth and the pointer is repaired from it. The
    # constraint already guarantees at most one active revision per scope, so
    # adopting it is not a guess.
    existing = session.exec(
        select(EntityGraphRevision)
        .where(col(EntityGraphRevision.project_id) == project_id)
        .where(col(EntityGraphRevision.status) == GRAPH_REVISION_ACTIVE)
        .where(exact_branch_scope_clause(EntityGraphRevision))
    ).first()
    if existing is not None:
        set_active_entity_graph_revision_pointer(session, revision=existing)
        session.flush()
        return existing

    revision_number = _next_revision_number(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
    )
    revision = EntityGraphRevision(
        tenant_id=tenant_id,
        project_id=project_id,
        revision_number=revision_number,
        status=GRAPH_REVISION_ACTIVE,
        label="Baseline graph revision",
        source_kind="baseline",
        activated_at=utcnow(),
        created_by=actor_id,
        activated_by=actor_id,
    )
    session.add(revision)
    session.flush()
    revision.metadata_json = {
        **dict(revision.metadata_json or {}),
        "membership_mode": "canonical_overrides",
        "membership_count": _revision_membership_count(session, revision.id),
    }
    revision.graph_signature = _entity_graph_revision_signature(
        session,
        revision=revision,
        parent=None,
    )
    set_active_entity_graph_revision_pointer(session, revision=revision)
    session.flush()
    # Born active, so it never passes through activation: certify its (empty)
    # effective set here, or every read walks the chain until a sweep does.
    persist_effective_memberships(session, revision=revision)
    return revision


def create_entity_graph_revision(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    source_kind: str,
    source_run_id: uuid.UUID | None = None,
    source_run_ids: list[uuid.UUID] | None = None,
    source_decision_id: uuid.UUID | None = None,
    source_decision_ids: list[uuid.UUID] | None = None,
    accepted_candidates: list[EntityResolutionCandidate] | None = None,
    actor_id: uuid.UUID | None = None,
    label: str | None = None,
) -> EntityGraphRevision:
    lock_entity_graph_revision_project(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
    )
    compile_started = perf_counter()
    compile_stage_timings: dict[str, float] = {}
    stage_started = perf_counter()
    stale_hard_identifier_decisions = stale_hard_identifier_decision_count(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        source_run_ids=_source_run_ids(
            source_run_id=source_run_id,
            source_run_ids=source_run_ids,
        ),
        source_decision_id=source_decision_id,
        source_decision_ids=source_decision_ids,
    )
    if stale_hard_identifier_decisions:
        raise IdentityResolutionError(
            "entity graph revision cannot compile stale hard-identifier decisions"
        )
    # No missing-endpoint preflight: winner/source/candidate FKs are
    # ON DELETE SET NULL (a dangling winner id cannot exist), and the retired
    # entity is hard-deleted BY the accepted merge itself - the old check
    # could only ever fail on that expected state, 500ing every single-accept
    # after its own merge.
    _record_compile_stage_timing(
        compile_stage_timings,
        "stale_hard_identifier_preflight",
        stage_started,
    )
    stage_started = perf_counter()
    parent = ensure_baseline_entity_graph_revision(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        actor_id=actor_id,
    )
    _record_compile_stage_timing(compile_stage_timings, "ensure_baseline", stage_started)
    stage_started = perf_counter()
    revision = EntityGraphRevision(
        tenant_id=tenant_id,
        project_id=project_id,
        revision_number=_next_revision_number(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
        ),
        status=GRAPH_REVISION_INACTIVE,
        parent_revision_id=parent.id,
        label=label,
        source_kind=source_kind,
        source_run_id=source_run_id,
        created_by=actor_id,
        metadata_json=_revision_manifest(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            source_kind=source_kind,
            source_run_id=source_run_id,
            source_decision_id=source_decision_id,
            source_decision_ids=source_decision_ids,
            source_run_ids=source_run_ids,
        ),
    )
    _record_compile_stage_timing(compile_stage_timings, "revision_manifest", stage_started)
    stage_started = perf_counter()
    session.add(revision)
    session.flush()
    _record_compile_stage_timing(compile_stage_timings, "revision_insert", stage_started)

    stage_started = perf_counter()
    membership_apply_strategy = _apply_accepted_decision_memberships(
        session,
        revision=revision,
        source_run_id=source_run_id,
        source_run_ids=source_run_ids,
        source_decision_id=source_decision_id,
        source_decision_ids=source_decision_ids,
        accepted_candidates=accepted_candidates,
    )
    mask_retracted_parent_memberships(session, revision=revision)
    session.flush()
    _record_compile_stage_timing(compile_stage_timings, "membership_apply", stage_started)
    stage_started = perf_counter()
    membership_count = _revision_membership_count(session, revision.id)
    _record_compile_stage_timing(compile_stage_timings, "membership_count", stage_started)
    revision.metadata_json = {
        **dict(revision.metadata_json or {}),
        "membership_mode": "canonical_overrides",
        "membership_apply_strategy": membership_apply_strategy,
        "membership_count": membership_count,
    }
    stage_started = perf_counter()
    revision.graph_signature = _entity_graph_revision_signature(
        session,
        revision=revision,
        parent=parent,
    )
    _record_compile_stage_timing(compile_stage_timings, "graph_signature", stage_started)
    _record_compile_stage_timing(compile_stage_timings, "total", compile_started)
    revision.metadata_json = {
        **dict(revision.metadata_json or {}),
        "compile_stage_timings_sec": compile_stage_timings,
    }
    session.add(revision)
    session.flush()
    return revision


def _source_run_ids(
    *,
    source_run_id: uuid.UUID | None,
    source_run_ids: list[uuid.UUID] | None,
) -> list[uuid.UUID]:
    values = list(source_run_ids or [])
    if source_run_id is not None:
        values.append(source_run_id)
    return list(dict.fromkeys(values))


def activate_entity_graph_revision(
    session: Session,
    *,
    revision_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None = None,
    force: bool = False,
    progress: "OperationProgressReporter | None" = None,
    run_progress: ActivationRunProgress | None = None,
    apply_read_model_in_transaction: bool = True,
    input_review_id: uuid.UUID | None = None,
) -> EntityGraphRevision:
    """Activate a revision; pass force=True to re-run a fresh active revision.

    ``progress`` streams stage boundaries out-of-band (its own engine
    connection), since nothing written through ``session`` is visible to
    pollers until this transaction commits. ``run_progress`` is the owning
    resolution run's reporter; every stage boundary and read-model batch
    probes it, which is where an operator cancel aborts the activation.

    The entity rewrite is the expensive part. With
    ``apply_read_model_in_transaction`` (the default: admin, repair and test
    paths) it runs here and activation stays atomic. The resolution worker
    passes False: the revision commits active with the rewrite marked
    pending in its metadata, and ``apply_pending_read_model`` finishes it in
    committed batches once this transaction is over.
    """

    activation_started = perf_counter()
    # Every recorded stage boundary probes the owning run's cancel. The
    # relationship suppression, self-loop holdback and integrity audit are
    # still single project-scale statements, so a boundary probe is the only
    # place a cancel can be observed around them.
    activation_stage_timings: dict[str, float] = ProgressReportingTimings(
        progress,
        on_stage=run_progress.checkpoint if run_progress is not None else None,
    )
    stage_started = perf_counter()
    revision = session.get(EntityGraphRevision, revision_id)
    if revision is None or revision.tenant_id != tenant_id:
        raise IdentityResolutionError("entity graph revision not found")
    # Activation must hold the project lock ITSELF, not trust its caller to.
    # Compile paths already hold it (pg_advisory_xact_lock is re-entrant, so
    # this is free for them), but fixpoint and the admin routes reach here
    # directly — and two concurrent activations now race the persisted
    # effective-membership write as well as the active-status flip. The lock
    # turns that race into a queue instead of a unique-constraint abort.
    lock_entity_graph_revision_project(
        session,
        tenant_id=tenant_id,
        project_id=revision.project_id,
    )
    if not force and activation_is_noop(session, revision=revision, tenant_id=tenant_id):
        return revision
    from backend.modules.permissions.data_access.resolution_authority import (
        require_resolution_authority,
    )

    try:
        require_resolution_authority(session, revision.project_id, actor_id)
    except PermissionError as exc:
        raise IdentityResolutionError(
            "Review this resolution's protected inputs before applying it"
        ) from exc
    assert_revision_evidence_fresh(
        session,
        revision=revision,
        tenant_id=tenant_id,
        source_run_ids=_source_run_ids(
            source_run_id=revision.source_run_id,
            source_run_ids=revision_manifest_source_run_ids(revision),
        ),
    )
    revision_survivor_preflight.assert_merge_survivors_exist(session, revision=revision)
    _record_compile_stage_timing(
        activation_stage_timings,
        "evidence_freshness_preflight",
        stage_started,
    )
    stage_started = perf_counter()
    suppressed_relationships = suppress_revision_specialization_self_loop_relationships(
        session,
        revision=revision,
    )
    _record_compile_stage_timing(
        activation_stage_timings,
        "relationship_specialization_self_loop_suppression",
        stage_started,
    )
    stage_started = perf_counter()
    # Ordering matters: the read model below derives archival from memberships,
    # so a merge must be reverted before it archives the entity it retires.
    #
    # Skipped for a checkpoint, and that is load-bearing. The hold-back decides
    # what is settled by asking whether a merge is already a direct row of the
    # active revision -- which is a delta holding one pass's merges. A
    # checkpoint restates every historical merge as its own direct row, so
    # against a delta predecessor every long-settled merge looks brand new and
    # therefore retractable. On a graph with any self-looping edge that would
    # delete settled memberships and permanently reject their decisions. A
    # checkpoint introduces no merges by construction, so it has nothing to
    # hold back.
    self_loop_holdback = (
        SelfLoopMergeHoldback(0, 0, 0, 0)
        if revision.source_kind == CHECKPOINT_SOURCE_KIND
        else hold_back_revision_self_loop_merges(session, revision=revision)
    )
    _record_compile_stage_timing(
        activation_stage_timings,
        "relationship_self_loop_merge_holdback",
        stage_started,
    )
    stage_started = perf_counter()
    # After the holdback (which can retract a merge) and before the read
    # model stages archival from memberships: a member left pointing at a
    # merged canonical would otherwise be hidden with its data unreachable.
    closed_merge_chains = settle_revision_memberships(session, revision=revision)
    _record_compile_stage_timing(activation_stage_timings, "merge_chain_closure", stage_started)
    stage_started = perf_counter()
    suppressed_relationships += suppress_revision_specialization_self_loop_relationships(
        session,
        revision=revision,
    )
    suppressed_branch_duplicates = (
        suppress_revision_branch_duplicate_self_loop_relationships(
            session,
            revision=revision,
        )
        if revision.source_kind != CHECKPOINT_SOURCE_KIND
        else 0
    )
    _record_compile_stage_timing(
        activation_stage_timings,
        "relationship_branch_duplicate_self_loop_suppression",
        stage_started,
    )
    stage_started = perf_counter()
    stmt = select(EntityGraphRevision).where(
        col(EntityGraphRevision.project_id) == revision.project_id,
        col(EntityGraphRevision.status) == GRAPH_REVISION_ACTIVE,
        # A branch has its own revision lineage. Unscoped, this select returns
        # Main's active revision through the read overlay and the deactivation
        # below tries to flip its status, which the branch write guard refuses
        # at flush. A branch deactivates only its own predecessor and leaves
        # Main's active revision standing until merge.
        exact_branch_scope_clause(EntityGraphRevision),
    )
    if tenant_id is None:
        stmt = stmt.where(col(EntityGraphRevision.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityGraphRevision.tenant_id) == tenant_id)
    active_revisions = list(session.exec(stmt))
    previous_active_revision_id = active_revisions[-1].id if active_revisions else None

    revision.activated_at = utcnow()
    read_model_started = stage_started
    read_model_staging = stage_read_model_membership_tables(
        session,
        revision=revision,
        previous_revision_id=previous_active_revision_id,
        stage_timings=activation_stage_timings,
    )
    _record_compile_stage_timing(activation_stage_timings, "read_model.staging", stage_started)
    stage_started = perf_counter()
    # Audit against the projected read model, before any entity row is
    # rewritten: a revision this gate rejects now fails in seconds instead of
    # after the whole table was rewritten and rolled back.
    relationship_integrity = assert_relationship_revision_integrity(
        session,
        revision=revision,
        projected_read_model=read_model_staging,
    )
    _record_compile_stage_timing(
        activation_stage_timings,
        "relationship_integrity_preflight",
        stage_started,
    )
    stage_started = perf_counter()
    # A merge or split changes which entity answers for which, never what is
    # attached to an entity. Counted after the audit (a rejected revision
    # skips it) and before anything below writes, checked once the rewrite
    # (when it runs here) is done.
    parity_ids = changed_membership_entity_ids(session, read_model_staging)
    facts_before = snapshot_entity_facts(session, parity_ids)
    _record_compile_stage_timing(activation_stage_timings, "fact_parity.count", stage_started)
    stage_started = perf_counter()
    deactivate_revisions(session, active_revisions, keep=revision.id)
    _record_compile_stage_timing(activation_stage_timings, "deactivate_previous", stage_started)

    stage_started = perf_counter()
    # After every membership mutation (the self-loop holdback is the last):
    # the persisted set is the walk's final answer, and the previous active
    # revision's set is pruned so a project scope holds one. Every hot read's
    # effective_revision_membership_cte then answers from that table with one
    # indexed select. The entity rewrite does not touch memberships.
    mark_revision_active(
        session, revision, previous_revision_id=previous_active_revision_id, actor_id=actor_id
    )
    _record_compile_stage_timing(activation_stage_timings, "mark_active", stage_started)
    stage_started = perf_counter()
    refresh_entity_graph_revision_metadata(
        session,
        revision=revision,
        activation_stage_timings=activation_stage_timings,
    )
    _record_compile_stage_timing(activation_stage_timings, "metadata_refresh", stage_started)
    stage_started = perf_counter()
    invalidate_network_graph_projection_cache(
        session,
        project_id=revision.project_id,
        tenant_id=tenant_id,
    )
    _record_compile_stage_timing(
        activation_stage_timings,
        "network_projection_invalidation",
        stage_started,
    )
    stage_started = perf_counter()
    publish_and_persist(
        session,
        build_domain_event(
            tenant_id=tenant_id,
            actor_id=actor_id,
            verb=ENTITY_GRAPH_REVISION_ACTIVATED_EVENT,
            project_id=revision.project_id,
            asset_kind="entity_graph_revision",
            asset_id=revision.id,
            payload={
                "revision_id": str(revision.id),
                "revision_number": revision.revision_number,
                "source_kind": revision.source_kind,
                "source_run_id": str(revision.source_run_id) if revision.source_run_id else None,
            },
        ),
    )
    _record_compile_stage_timing(activation_stage_timings, "domain_event", stage_started)
    _record_compile_stage_timing(activation_stage_timings, "total", activation_started)
    if apply_read_model_in_transaction:
        stage_started = perf_counter()
        apply_read_model(
            session,
            staging=read_model_staging,
            actor_id=actor_id,
            stage_timings=activation_stage_timings,
            run_progress=run_progress,
            input_review_id=input_review_id,
        )
        drop_read_model_temp_tables(session)
        _record_compile_stage_timing(activation_stage_timings, "read_model.apply", stage_started)
    else:
        mark_read_model_pending(revision, previous_revision_id=previous_active_revision_id)
    _record_compile_stage_timing(activation_stage_timings, "read_model.total", read_model_started)
    stage_started = perf_counter()
    assert_fact_parity_since(session, facts_before)
    _record_compile_stage_timing(activation_stage_timings, "fact_parity.check", stage_started)
    revision.metadata_json = {
        **dict(revision.metadata_json or {}),
        "relationship_integrity": relationship_integrity.as_metadata(),
        "suppressed_specialization_self_loop_relationships": suppressed_relationships,
        "suppressed_branch_duplicate_self_loop_relationships": suppressed_branch_duplicates,
        "self_loop_merge_holdback": self_loop_holdback.as_metadata(),
        "closed_merge_chains": closed_merge_chains,
        "activation_stage_timings_sec": activation_stage_timings,
    }
    session.add(revision)
    session.flush()
    checkpoint_if_chain_is_deep(
        session,
        activated=revision,
        tenant_id=tenant_id,
        actor_id=actor_id,
        apply_read_model_in_transaction=apply_read_model_in_transaction,
    )
    return revision


def refresh_entity_graph_revision_metadata(
    session: Session,
    *,
    revision: EntityGraphRevision,
    activation_stage_timings: dict[str, float] | None = None,
) -> EntityGraphRevision:
    """Refresh derived revision metadata after the active read model changes."""

    parent = (
        session.get(EntityGraphRevision, revision.parent_revision_id)
        if revision.parent_revision_id is not None
        else None
    )
    started = perf_counter()
    membership_count = current_effective_revision_membership_count(
        session,
        revision=revision,
    )
    _record_optional_stage_timing(
        activation_stage_timings,
        "metadata_refresh.membership_count",
        started,
    )
    revision.metadata_json = {
        **dict(revision.metadata_json or {}),
        "membership_mode": "canonical_overrides",
        "membership_count": membership_count,
    }
    started = perf_counter()
    revision.graph_signature = _entity_graph_revision_signature(
        session,
        revision=revision,
        parent=parent,
    )
    _record_optional_stage_timing(
        activation_stage_timings,
        "metadata_refresh.graph_signature",
        started,
    )
    session.add(revision)
    session.flush()
    return revision


def _record_compile_stage_timing(
    stage_timings: dict[str, float],
    stage_name: str,
    started: float,
) -> None:
    stage_timings[stage_name] = round(perf_counter() - started, 6)


def _record_optional_stage_timing(
    stage_timings: dict[str, float] | None,
    stage_name: str,
    started: float,
) -> None:
    if stage_timings is not None:
        _record_compile_stage_timing(stage_timings, stage_name, started)
