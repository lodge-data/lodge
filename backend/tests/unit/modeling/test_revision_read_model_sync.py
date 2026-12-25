"""Deferred entity read model: activation commits first, the rewrite follows."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, text
from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
from backend.models.access.users import User
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    GRAPH_REVISION_INACTIVE,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.revisions import (
    revision_read_model_apply,
)
from backend.modules.ontology.identity_resolution.revisions.revision_read_model import (
    READ_MODEL_SYNC_KEY,
    projected_archive_state,
    read_model_is_pending,
    stage_read_model_membership_tables,
)
from backend.modules.ontology.identity_resolution.revisions.revision_read_model_sync import (
    apply_pending_read_model,
    complete_pending_read_model,
    pinned_session,
)
from backend.modules.ontology.identity_resolution.types import ResolutionRunCancelled
from backend.tests.conftest import DEFAULT_TEST_TENANT_ID
from backend.tests.unit.ontology.test_identity_resolution_revision_activation import (
    _merge_pairs,
    _RecordingRunProgress,
)


def _activate_deferred(db_session: Session, project: Project, *, pairs: int):
    revision, winners, retired = _merge_pairs(db_session, project, pairs=pairs)
    activated = ir.activate_entity_graph_revision(
        db_session,
        revision_id=revision.id,
        tenant_id=project.tenant_id,
        apply_read_model_in_transaction=False,
    )
    db_session.commit()
    return activated, winners, retired


def _archived_ids(db_session: Session, entities) -> set:
    for entity in entities:
        db_session.refresh(entity)
    return {entity.id for entity in entities if entity.archived_at is not None}


def test_deferred_activation_commits_graph_before_any_entity_rewrite(
    db_session: Session,
    project: Project,
) -> None:
    activated, winners, retired = _activate_deferred(db_session, project, pairs=3)

    assert activated.status == GRAPH_REVISION_ACTIVE
    assert read_model_is_pending(activated)
    assert _archived_ids(db_session, retired) == set()
    for winner in winners:
        assert "hometown" not in (winner.properties or {})

    progress = _RecordingRunProgress()
    apply_pending_read_model(
        db_session, revision=activated, run_progress=progress, run_actor_id=None
    )

    db_session.refresh(activated)
    assert not read_model_is_pending(activated)
    assert activated.metadata_json[READ_MODEL_SYNC_KEY]["status"] == "applied"
    assert _archived_ids(db_session, retired) == {entity.id for entity in retired}
    for winner in winners:
        db_session.refresh(winner)
        assert winner.properties["hometown"].startswith("Town ")
        assert any(alias.startswith("G. Retired") for alias in winner.aliases)
    assert progress.started_operations() == [
        "graph_archive_members",
        "graph_restore_canonicals",
        "graph_fold_member_identity",
    ]
    # Applying again is a no-op that never rewrites an unchanged row.
    stamps = {winner.id: winner.updated_at for winner in winners}
    activated.metadata_json = {
        **activated.metadata_json,
        READ_MODEL_SYNC_KEY: {"status": "pending", "previous_revision_id": None},
    }
    db_session.add(activated)
    db_session.commit()
    apply_pending_read_model(db_session, revision=activated, run_progress=None, run_actor_id=None)
    for winner in winners:
        db_session.refresh(winner)
        assert winner.updated_at == stamps[winner.id]


def test_preflight_completes_a_rewrite_left_pending(
    db_session: Session,
    project: Project,
) -> None:
    activated, _winners, retired = _activate_deferred(db_session, project, pairs=2)

    assert complete_pending_read_model(
        db_session, project_id=project.id, run_progress=None, run_actor_id=None
    )
    assert _archived_ids(db_session, retired) == {entity.id for entity in retired}
    db_session.refresh(activated)
    assert not read_model_is_pending(activated)
    assert not complete_pending_read_model(
        db_session, project_id=project.id, run_progress=None, run_actor_id=None
    )


def test_cancel_between_committed_batches_keeps_revision_active_and_pending(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(revision_read_model_apply, "READ_MODEL_BATCH_SIZE", 1)
    monkeypatch.setattr(revision_read_model_apply, "READ_MODEL_BATCH_PAUSE_RATIO", 0)
    activated, _winners, retired = _activate_deferred(db_session, project, pairs=3)

    with pytest.raises(ResolutionRunCancelled):
        apply_pending_read_model(
            db_session,
            revision=activated,
            run_progress=_RecordingRunProgress(cancel_after_batches=1),
            run_actor_id=None,
        )
    db_session.rollback()

    db_session.refresh(activated)
    assert activated.status == GRAPH_REVISION_ACTIVE
    assert read_model_is_pending(activated)
    # Batches that completed before the cancel was observed stayed committed;
    # the cancel is observed after a batch commits, never mid-statement.
    assert 0 < len(_archived_ids(db_session, retired)) < 3

    apply_pending_read_model(db_session, revision=activated, run_progress=None, run_actor_id=None)
    assert _archived_ids(db_session, retired) == {entity.id for entity in retired}


def test_superseded_pending_revision_is_closed_without_rewriting(
    db_session: Session,
    project: Project,
) -> None:
    activated, _winners, retired = _activate_deferred(db_session, project, pairs=1)
    activated.status = GRAPH_REVISION_INACTIVE
    db_session.add(activated)
    db_session.commit()

    apply_pending_read_model(db_session, revision=activated, run_progress=None, run_actor_id=None)

    db_session.refresh(activated)
    assert activated.metadata_json[READ_MODEL_SYNC_KEY]["status"] == "superseded"
    assert _archived_ids(db_session, retired) == set()


def test_projected_archived_state_matches_the_rewrite(
    db_session: Session,
    project: Project,
) -> None:
    """The audit sees, before any rewrite, what the rewrite will produce."""

    revision, winners, retired = _merge_pairs(db_session, project, pairs=2)
    # A canonical archived today is restored by activation; the projection
    # must already read it as live, or the audit would fail a good revision.
    winners[0].archived_at = winners[0].updated_at
    db_session.add(winners[0])
    db_session.flush()
    staging = stage_read_model_membership_tables(
        db_session, revision=revision, previous_revision_id=None
    )
    projected = projected_archive_state(staging)
    rows = db_session.execute(
        text(
            f"""
            SELECT e.id, ({projected.archived_at})
            FROM entities e
            {projected.joins}
            WHERE e.project_id = :project_id
            """
        ),
        {"project_id": project.id, "projected_archived_at": staging.archived_at},
    ).all()
    projected = {row[0]: row[1] for row in rows}
    for winner in winners:
        assert projected[winner.id] is None
    for loser in retired:
        assert projected[loser.id] is not None
    db_session.rollback()


def test_activation_fails_fast_when_the_graph_is_invalid(
    db_session: Session,
    project: Project,
) -> None:
    """An invalid revision is rejected before a single entity row is touched."""

    revision, _winners, retired = _merge_pairs(db_session, project, pairs=2)
    db_session.execute(
        text(
            """
            INSERT INTO entity_relationships (
                id, tenant_id, project_id, relationship_type, from_entity_id, to_entity_id,
                review_status, created_at, updated_at
            )
            VALUES (gen_random_uuid(), :tenant_id, :project_id, 'undefined_self_loop',
                    :entity_id, :entity_id, 'accepted', now(), now())
            """
        ),
        {"tenant_id": project.tenant_id, "project_id": project.id, "entity_id": retired[0].id},
    )
    db_session.flush()
    with pytest.raises(Exception, match="cannot activate with invalid canonical relationships"):
        ir.activate_entity_graph_revision(
            db_session,
            revision_id=revision.id,
            tenant_id=project.tenant_id,
            apply_read_model_in_transaction=False,
        )
    db_session.rollback()
    db_session.refresh(revision)
    assert revision.status != GRAPH_REVISION_ACTIVE
    assert _archived_ids(db_session, retired) == set()


def test_successor_of_a_pending_revision_folds_every_pair(
    db_session: Session,
    project: Project,
) -> None:
    """A predecessor whose rewrite never ran leaves nothing to subtract."""

    first, winners, _retired = _activate_deferred(db_session, project, pairs=2)
    # Activate a checkpoint-like successor without applying the first rewrite.
    from backend.modules.ontology.identity_resolution.revisions.revision_checkpoint import (
        create_checkpoint_entity_graph_revision,
    )

    checkpoint = create_checkpoint_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        actor_id=None,
        label="test checkpoint",
    )
    ir.activate_entity_graph_revision(
        db_session,
        revision_id=checkpoint.id,
        tenant_id=project.tenant_id,
        apply_read_model_in_transaction=False,
    )
    db_session.commit()
    db_session.refresh(first)
    assert first.metadata_json[READ_MODEL_SYNC_KEY]["status"] == "superseded"

    assert complete_pending_read_model(
        db_session, project_id=project.id, run_progress=None, run_actor_id=None
    )
    for winner in winners:
        db_session.refresh(winner)
        assert winner.properties["hometown"].startswith("Town ")


def test_pinned_session_keeps_temp_tables_across_commits(engine) -> None:
    """Temp tables belong to the connection; the apply must keep that connection.

    A session bound to a pooled engine may return from ``commit()`` on a
    different connection, which is invisible to the connection-bound test
    session, so this exercises the engine-bound case directly.
    """

    with Session(engine) as pooled:
        with pinned_session(pooled) as pinned:
            assert pinned is not pooled
            pinned.execute(text("CREATE TEMP TABLE tmp_pinned_probe (id int)"))
            pinned.commit()
            pinned.execute(text("INSERT INTO tmp_pinned_probe VALUES (1)"))
            pinned.commit()
            assert pinned.execute(text("SELECT count(*) FROM tmp_pinned_probe")).scalar() == 1
            pinned.execute(text("DROP TABLE tmp_pinned_probe"))
            pinned.commit()


def test_deferred_rewrite_leaves_connection_for_progress(engine) -> None:
    """Exercise the worker's two-slot pool, including its independent writer."""
    pool = create_engine(engine.url, pool_size=2, max_overflow=0, pool_timeout=0.2)
    created_project_id = None
    created_owner_id = None

    class DatabaseProgress(_RecordingRunProgress):
        def operation_start(self, operation, *, label, unit, total=None):
            with Session(pool) as reporting:
                assert reporting.execute(text("SELECT 1")).scalar_one() == 1
            super().operation_start(operation, label=label, unit=unit, total=total)

    try:
        with Session(pool) as worker:
            owner = User(
                email="read-model-pool@test.local",
                display_name="Read model test",
                tenant_id=DEFAULT_TEST_TENANT_ID,
            )
            worker.add(owner)
            worker.flush()
            project = Project(
                name="Deferred rewrite pool regression",
                owner_id=owner.id,
                tenant_id=DEFAULT_TEST_TENANT_ID,
            )
            worker.add(project)
            worker.commit()
            created_project_id = project.id
            created_owner_id = owner.id
            activated, winners, retired = _activate_deferred(worker, project, pairs=2)
            progress = DatabaseProgress()
            assert complete_pending_read_model(
                worker, project_id=project.id, run_progress=progress, run_actor_id=None
            )
            assert not read_model_is_pending(activated)
            assert _archived_ids(worker, retired) == {row.id for row in retired}
            assert "graph_fold_member_identity" in progress.started_operations()
            for winner in winners:
                worker.refresh(winner)
                assert winner.properties["hometown"].startswith("Town ")
    finally:
        if created_project_id is not None and created_owner_id is not None:
            with Session(pool) as cleanup:
                project = cleanup.get(Project, created_project_id)
                owner = cleanup.get(User, created_owner_id)
                if project is not None:
                    cleanup.delete(project)
                    cleanup.flush()
                if owner is not None:
                    cleanup.delete(owner)
                cleanup.commit()
        pool.dispose()
