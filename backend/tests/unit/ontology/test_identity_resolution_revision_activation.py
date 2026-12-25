from datetime import datetime, timezone

import pytest
from sqlalchemy import func
from sqlmodel import Session, col, select

import backend.modules.ontology.identity_resolution as ir
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    GRAPH_REVISION_INACTIVE,
    IDENTIFIER_CLAIM_VALID,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
    EntityIdentifierClaim,
    EntityResolutionContract,
)
from backend.models.projects.projects import Project
from backend.modules.assets import (
    AssetKind,
    SortDirection,
    SortField,
    count_project_assets,
    list_project_assets,
)
from backend.modules.ontology.identity_resolution.revisions.revision_memberships import (
    _previous_revision_has_no_effective_memberships,
)
from backend.modules.ontology.identity_resolution.types import ResolutionRunCancelled
from backend.modules.ontology.read_model_entities import (
    active_entity_aggregates,
    active_entity_counts_by_type,
    active_entity_ids_for_project,
)

pytestmark = pytest.mark.usefixtures("acting_admin")


def test_revision_activation_repairs_stale_effective_members(
    db_session: Session,
    project: Project,
) -> None:
    now = datetime.now(timezone.utc)
    alpha_winner = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="alpha_person",
        canonical_name="Alpha Winner",
        aliases=[],
        properties={"orcid": "0000-0002-1825-0097"},
        mention_count=2,
        source_documents=[],
        created_at=now,
        updated_at=now,
    )
    alpha_retired = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="alpha_person",
        canonical_name="Alpha Retired",
        aliases=[],
        properties={"orcid": "0000-0002-1825-0097"},
        mention_count=1,
        source_documents=[],
        created_at=now,
        updated_at=now,
    )
    beta_winner = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="beta_org",
        canonical_name="Beta Winner",
        aliases=[],
        properties={"ror_id": "https://ror.org/03yrm5c26"},
        mention_count=2,
        source_documents=[],
        created_at=now,
        updated_at=now,
    )
    beta_retired = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="beta_org",
        canonical_name="Beta Retired",
        aliases=[],
        properties={"ror_id": "https://ror.org/03yrm5c26"},
        mention_count=1,
        source_documents=[],
        created_at=now,
        updated_at=now,
    )
    alpha_contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="alpha_person",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=["orcid"],
        weak_identifier_namespaces=[],
        activation_gate_config={"enabled": True},
    )
    beta_contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="beta_org",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=["ror_id"],
        weak_identifier_namespaces=[],
        activation_gate_config={"enabled": True},
    )
    db_session.add_all(
        [
            alpha_winner,
            alpha_retired,
            beta_winner,
            beta_retired,
            alpha_contract,
            beta_contract,
        ]
    )
    db_session.flush()
    _identifier_claims(
        db_session,
        project=project,
        namespace_name="orcid",
        entity_type_name="alpha_person",
        normalized_value="0000-0002-1825-0097",
        entities=[alpha_winner, alpha_retired],
    )
    _identifier_claims(
        db_session,
        project=project,
        namespace_name="ror_id",
        entity_type_name="beta_org",
        normalized_value="https://ror.org/03yrm5c26",
        entities=[beta_winner, beta_retired],
    )
    db_session.commit()

    alpha_result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=alpha_contract.id,
        apply_auto_merge=True,
    )
    assert alpha_result.graph_revision is not None
    assert set(alpha_result.graph_revision.metadata_json["compile_stage_timings_sec"]) == {
        "stale_hard_identifier_preflight",
        "ensure_baseline",
        "revision_manifest",
        "revision_insert",
        "membership_apply",
        "membership_count",
        "graph_signature",
        "total",
    }
    ir.activate_entity_graph_revision(
        db_session,
        revision_id=alpha_result.graph_revision.id,
        tenant_id=project.tenant_id,
    )
    db_session.refresh(alpha_retired)
    assert alpha_retired.archived_at is not None
    assert _active_counts(db_session, project)["alpha_person"] == 1

    beta_result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=beta_contract.id,
        apply_auto_merge=True,
    )
    assert beta_result.graph_revision is not None
    ir.activate_entity_graph_revision(
        db_session,
        revision_id=beta_result.graph_revision.id,
        tenant_id=project.tenant_id,
    )

    archived_count = db_session.exec(
        select(func.count(col(Entity.id))).where(
            col(Entity.project_id) == project.id,
            col(Entity.archived_at).is_not(None),
        )
    ).one()
    assert int(archived_count or 0) == 2
    assert _active_counts(db_session, project)["alpha_person"] == 1
    assert _active_counts(db_session, project)["beta_org"] == 1
    db_session.refresh(alpha_retired)
    assert alpha_retired.archived_at is not None


def test_revision_activation_restores_archived_canonical_keeper(
    db_session: Session,
    project: Project,
) -> None:
    now = datetime.now(timezone.utc)
    canonical = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="institution",
        canonical_name="Fiona Stanley Hospital",
        aliases=[],
        properties={},
        mention_count=2,
        archived_at=now,
    )
    duplicate = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="institution",
        canonical_name="Fiona Stanley Hospital",
        aliases=[],
        properties={},
        mention_count=3,
    )
    independent = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="institution",
        canonical_name="Independent Hospital",
        aliases=[],
        properties={},
        mention_count=4,
    )
    db_session.add_all([canonical, duplicate, independent])
    db_session.commit()

    baseline = ir.ensure_baseline_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=baseline.revision_number + 1,
        status=GRAPH_REVISION_INACTIVE,
        parent_revision_id=baseline.id,
        source_kind="resolution_run",
    )
    db_session.add(revision)
    db_session.flush()
    db_session.add(
        EntityGraphRevisionMembership(
            tenant_id=project.tenant_id,
            project_id=project.id,
            revision_id=revision.id,
            canonical_entity_id=canonical.id,
            member_entity_id=duplicate.id,
            membership_status="merged",
        )
    )
    db_session.commit()

    ir.activate_entity_graph_revision(
        db_session,
        revision_id=revision.id,
        tenant_id=project.tenant_id,
    )
    db_session.flush()

    db_session.refresh(canonical)
    db_session.refresh(duplicate)
    db_session.refresh(revision)
    assert set(revision.metadata_json["activation_stage_timings_sec"]) >= {
        "deactivate_previous",
        "mark_active",
        "read_model.drop_temp_tables",
        "read_model.new_effective_members",
        "read_model.new_effective_member_indexes",
        "read_model.restore_canonicals",
        "read_model.total",
        "metadata_refresh",
        "metadata_refresh.membership_count",
        "metadata_refresh.graph_signature",
        "network_projection_invalidation",
        "domain_event",
        "total",
    }
    assert canonical.archived_at is None
    assert duplicate.archived_at is not None

    aggregate = active_entity_aggregates(
        db_session,
        project_id=project.id,
        entity_ids=[canonical.id],
    )[canonical.id]
    assert aggregate.merged_mentions == 3
    assert aggregate.merged_records == 1

    # The active graph revision is authoritative even if a stale writer restores
    # the member row's raw archive flag.
    duplicate.archived_at = None
    db_session.add(duplicate)
    db_session.commit()

    workspace_rows = list_project_assets(
        db_session,
        project.id,
        kinds=[AssetKind.ENTITY],
    )
    assert duplicate.id not in {row.id for row in workspace_rows}
    assert (
        count_project_assets(
            db_session,
            project.id,
            kinds=[AssetKind.ENTITY],
        )
        == 2
    )
    workspace_entity = next(row for row in workspace_rows if row.id == canonical.id)
    assert workspace_entity.size_metric == 5
    assert workspace_entity.merged_record_count == 2
    size_sorted = list_project_assets(
        db_session,
        project.id,
        kinds=[AssetKind.ENTITY],
        sort=SortField.SIZE,
        direction=SortDirection.DESC,
    )
    assert [row.id for row in size_sorted[:2]] == [canonical.id, independent.id]
    assert _active_counts(db_session, project)["institution"] == 2
    assert revision.metadata_json["membership_count"] == 3
    assert revision.graph_signature


def test_newer_canonical_direction_overrides_reverse_parent_membership(
    db_session: Session,
    project: Project,
) -> None:
    now = datetime.now(timezone.utc)
    older_canonical = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="institution",
        canonical_name="Older canonical",
        mention_count=1,
    )
    newer_canonical = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="institution",
        canonical_name="Newer canonical",
        mention_count=2,
    )
    db_session.add_all([older_canonical, newer_canonical])
    db_session.flush()
    parent = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_INACTIVE,
        source_kind="test",
        metadata_json={},
    )
    db_session.add(parent)
    db_session.flush()
    child = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=2,
        status=GRAPH_REVISION_ACTIVE,
        parent_revision_id=parent.id,
        source_kind="test",
        metadata_json={},
    )
    db_session.add(child)
    db_session.flush()
    db_session.add_all(
        [
            EntityGraphRevisionMembership(
                tenant_id=project.tenant_id,
                project_id=project.id,
                revision_id=parent.id,
                canonical_entity_id=older_canonical.id,
                member_entity_id=newer_canonical.id,
                membership_status="merged",
                entity_snapshot={},
                created_at=now,
                updated_at=now,
            ),
            EntityGraphRevisionMembership(
                tenant_id=project.tenant_id,
                project_id=project.id,
                revision_id=child.id,
                canonical_entity_id=newer_canonical.id,
                member_entity_id=older_canonical.id,
                membership_status="merged",
                entity_snapshot={},
                created_at=now,
                updated_at=now,
            ),
        ]
    )
    project.active_entity_graph_revision_id = child.id
    db_session.add(project)
    db_session.commit()

    visible_ids = active_entity_ids_for_project(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="institution",
    )
    assert visible_ids == [newer_canonical.id]


def test_empty_root_revision_is_the_only_empty_previous_fast_path(
    db_session: Session,
    project: Project,
) -> None:
    baseline = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_ACTIVE,
        source_kind="baseline",
    )
    child = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=2,
        status=GRAPH_REVISION_INACTIVE,
        parent_revision_id=baseline.id,
        source_kind="resolution_run",
    )
    db_session.add_all([baseline, child])
    db_session.flush()

    assert _previous_revision_has_no_effective_memberships(
        db_session,
        previous_revision_id=baseline.id,
    )
    assert not _previous_revision_has_no_effective_memberships(
        db_session,
        previous_revision_id=child.id,
    )

    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Merged Person",
        aliases=[],
        properties={},
    )
    db_session.add(entity)
    db_session.flush()
    db_session.add(
        EntityGraphRevisionMembership(
            tenant_id=project.tenant_id,
            project_id=project.id,
            revision_id=baseline.id,
            canonical_entity_id=entity.id,
            member_entity_id=entity.id,
            membership_status="merged",
        )
    )
    db_session.flush()

    assert not _previous_revision_has_no_effective_memberships(
        db_session,
        previous_revision_id=baseline.id,
    )


def _identifier_claims(
    session: Session,
    *,
    project: Project,
    namespace_name: str,
    entity_type_name: str,
    normalized_value: str,
    entities: list[Entity],
) -> None:
    namespace = {
        row.name: row for row in ir.seed_identity_namespaces(session, tenant_id=project.tenant_id)
    }[namespace_name]
    session.add_all(
        [
            EntityIdentifierClaim(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_id=entity.id,
                entity_type_name=entity_type_name,
                namespace_id=namespace.id,
                namespace_name=namespace.name,
                raw_value=normalized_value,
                normalized_value=normalized_value,
                validation_status=IDENTIFIER_CLAIM_VALID,
                source_asset_kind="unit_test",
                source_locator={"entity": str(entity.id)},
            )
            for entity in entities
        ]
    )


def _active_counts(session: Session, project: Project) -> dict[str, int]:
    return active_entity_counts_by_type(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )


class _RecordingRunProgress:
    """Stand-in for ``ResolutionRunProgress``: records calls, optionally cancels."""

    def __init__(
        self,
        *,
        cancel_after_batches: int | None = None,
        cancel_on_checkpoint: bool = False,
    ) -> None:
        self.calls: list[tuple[str, object]] = []
        self.checkpoints = 0
        self._cancel_after_batches = cancel_after_batches
        self._cancel_on_checkpoint = cancel_on_checkpoint
        self._batches = 0

    def checkpoint(self) -> None:
        self.checkpoints += 1
        if self._cancel_on_checkpoint:
            raise ResolutionRunCancelled("cancelled at an activation stage boundary")

    def operation_start(
        self,
        operation: str,
        *,
        label: str,
        unit: str,
        total: int | None = None,
    ) -> None:
        self.calls.append(("start", (operation, label, unit, total)))

    def operation_progress_set(self, completed: int) -> None:
        self._batches += 1
        self.calls.append(("progress", completed))
        if self._cancel_after_batches is not None and self._batches > self._cancel_after_batches:
            raise ResolutionRunCancelled("cancelled mid-activation")

    def operation_clear(self) -> None:
        self.calls.append(("clear", None))

    def started_operations(self) -> list[str]:
        return [str(call[0]) for kind, call in self.calls if kind == "start"]


def _merge_pairs(db_session: Session, project: Project, *, pairs: int) -> tuple:
    """Create ``pairs`` hard-identifier pairs and compile (not activate) a revision."""

    now = datetime.now(timezone.utc)
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="gamma_person",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=["orcid"],
        weak_identifier_namespaces=[],
        activation_gate_config={"enabled": True},
    )
    db_session.add(contract)
    winners: list[Entity] = []
    retired: list[Entity] = []
    for index in range(pairs):
        orcid = f"0000-0002-1825-{index:04d}"
        winner = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="gamma_person",
            canonical_name=f"Gamma Winner {index}",
            aliases=[],
            properties={"orcid": orcid},
            mention_count=2,
            source_documents=[],
            created_at=now,
            updated_at=now,
        )
        loser = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="gamma_person",
            canonical_name=f"Gamma Retired {index}",
            aliases=[f"G. Retired {index}"],
            properties={"orcid": orcid, "hometown": f"Town {index}"},
            mention_count=1,
            source_documents=[],
            created_at=now,
            updated_at=now,
        )
        db_session.add_all([winner, loser])
        winners.append(winner)
        retired.append(loser)
    db_session.flush()
    for winner, loser in zip(winners, retired, strict=True):
        _identifier_claims(
            db_session,
            project=project,
            namespace_name="orcid",
            entity_type_name="gamma_person",
            normalized_value=winner.properties["orcid"],
            entities=[winner, loser],
        )
    db_session.commit()
    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        apply_auto_merge=True,
    )
    assert result.graph_revision is not None
    db_session.commit()
    return result.graph_revision, winners, retired


def test_revision_activation_batches_read_model_and_reports_progress(
    db_session: Session,
    project: Project,
    monkeypatch,
) -> None:
    """Every read-model write runs per key batch and advances the run progress.

    Batch size 1 forces one statement per member/canonical, so this proves
    the batched statements together produce exactly the unbatched result:
    every member retired, every canonical gap-filled and aliased.
    """

    from backend.modules.ontology.identity_resolution.revisions import (
        revision_read_model_apply,
    )

    monkeypatch.setattr(revision_read_model_apply, "READ_MODEL_BATCH_SIZE", 1)
    revision, winners, retired = _merge_pairs(db_session, project, pairs=3)
    progress = _RecordingRunProgress()

    ir.activate_entity_graph_revision(
        db_session,
        revision_id=revision.id,
        tenant_id=project.tenant_id,
        run_progress=progress,
    )
    db_session.commit()

    for index, (winner, loser) in enumerate(zip(winners, retired, strict=True)):
        db_session.refresh(winner)
        db_session.refresh(loser)
        assert loser.archived_at is not None
        assert winner.archived_at is None
        assert winner.properties["hometown"] == f"Town {index}"
        assert set(winner.aliases) == {f"Gamma Retired {index}", f"G. Retired {index}"}
    assert _active_counts(db_session, project)["gamma_person"] == 3

    assert progress.started_operations() == [
        "graph_archive_members",
        "graph_restore_canonicals",
        "graph_fold_member_identity",
    ]
    assert all(call[3] == 3 for kind, call in progress.calls if kind == "start")
    progress_by_operation: dict[str, list[int]] = {}
    current = ""
    for kind, call in progress.calls:
        if kind == "start":
            current = call[0]
        elif kind == "progress":
            progress_by_operation.setdefault(current, []).append(call)
    assert progress_by_operation == {
        "graph_archive_members": [1, 2, 3],
        "graph_restore_canonicals": [1, 2, 3],
        "graph_fold_member_identity": [1, 2, 3],
    }
    assert progress.calls[-1] == ("clear", None)
    # Every activation stage boundary (relationship audit, holdback, read
    # model, integrity, metadata) probed for cancel.
    assert progress.checkpoints >= 10


def test_revision_activation_cancel_between_batches_leaves_graph_untouched(
    db_session: Session,
    project: Project,
    monkeypatch,
) -> None:
    from backend.modules.ontology.identity_resolution.revisions import (
        revision_read_model_apply,
    )

    monkeypatch.setattr(revision_read_model_apply, "READ_MODEL_BATCH_SIZE", 1)
    revision, _winners, retired = _merge_pairs(db_session, project, pairs=3)

    with pytest.raises(ResolutionRunCancelled):
        ir.activate_entity_graph_revision(
            db_session,
            revision_id=revision.id,
            tenant_id=project.tenant_id,
            run_progress=_RecordingRunProgress(cancel_after_batches=1),
        )
    db_session.rollback()

    for loser in retired:
        db_session.refresh(loser)
        assert loser.archived_at is None
    db_session.refresh(revision)
    assert revision.status != GRAPH_REVISION_ACTIVE


def test_revision_activation_cancel_at_stage_boundary_before_read_model(
    db_session: Session,
    project: Project,
) -> None:
    """A cancel is observed between the relationship steps and the read model.

    Those steps are single project-scale statements, so the stage boundary is
    the only place a cancel can land before the entities table is rewritten.
    """

    revision, _winners, retired = _merge_pairs(db_session, project, pairs=2)
    progress = _RecordingRunProgress(cancel_on_checkpoint=True)

    with pytest.raises(ResolutionRunCancelled):
        ir.activate_entity_graph_revision(
            db_session,
            revision_id=revision.id,
            tenant_id=project.tenant_id,
            run_progress=progress,
        )
    db_session.rollback()

    assert progress.started_operations() == []
    for loser in retired:
        db_session.refresh(loser)
        assert loser.archived_at is None
