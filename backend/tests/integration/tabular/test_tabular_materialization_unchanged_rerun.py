"""A compiled rerun writes only the prior entities whose source row changed."""

# ruff: noqa: F403,F405

from __future__ import annotations

from datetime import datetime

from sqlalchemy import text

import backend.modules.ontology.identity_resolution as ir
import backend.modules.ontology.tabular_mapping.materialization.postprocessing as postprocessing
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.base import utcnow
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_INACTIVE,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.tabular_mapping.property_index_runs import (
    property_index_entity_page,
    schedule_property_index_run,
)
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import *  # noqa: F403

pytestmark = pytest.mark.integration

_ROWS = [
    {"team_id": "duke", "team_name": "Duke", "conference": "ACC"},
    {"team_id": "unc", "team_name": "North Carolina", "conference": "ACC"},
    {"team_id": "kansas", "team_name": "Kansas", "conference": "Big 12"},
]


def _row_mode_mapping(session: Session, table: DataTable) -> TabularOntologyMapping:
    mapping = _mapping(
        session,
        table,
        entity_type="team",
        identity_columns=["team_id"],
        name_column="team_name",
        property_mappings=[{"property": "conference", "column": "conference", "type": "string"}],
    )
    mapping.mapping_config = {**mapping.mapping_config, "property_provenance_mode": "row"}
    session.add(mapping)
    session.commit()
    session.refresh(mapping)
    return mapping


def _setup(
    session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> tuple[DataTable, dict[uuid.UUID, list[dict[str, Any]]]]:
    monkeypatch.setenv("LODGE_TABULAR_RELATIONSHIP_LEDGER_MODE", "bundled")
    _seed_ontology(
        session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["team"]
    )
    table = _datatable(
        session,
        project,
        name="Teams",
        columns=_columns("team_id", "team_name", "conference"),
        pk_columns=["team_id"],
        row_count=len(_ROWS),
    )
    rows_by_table = {table.id: [dict(row) for row in _ROWS]}
    _patch_rows(monkeypatch, rows_by_table)
    return table, rows_by_table


def _run(
    session: Session, *, mapping: TabularOntologyMapping, table: DataTable, project: Project
) -> TabularOntologyMaterializationRun:
    run = materialize_tabular_ontology_mapping(
        session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    session.commit()
    session.expire_all()
    assert run.status == "completed", run.failures
    return run


def _entity_stamps(session: Session, project: Project) -> dict[str, datetime]:
    return {entity.canonical_name: entity.updated_at for entity in _entities(session, project)}


def _typed_rows(session: Session, project: Project) -> dict[tuple[str, str], tuple[str, datetime]]:
    names = {entity.id: entity.canonical_name for entity in _entities(session, project)}
    rows = session.scalars(
        select(OntologyPropertyValue).where(col(OntologyPropertyValue.project_id) == project.id)
    ).all()
    return {
        (names[row.entity_id], row.property_name): (row.raw_text, row.updated_at)
        for row in rows
        if row.entity_id is not None
    }


def _typed_row_physical_state(session: Session, project: Project) -> list[tuple[Any, ...]]:
    return list(
        session.execute(
            text(
                "SELECT id, ctid::text, created_at, updated_at, entity_id, property_name, "
                "raw_text, value_type, value_text, value_number, value_boolean, value_date, "
                "parse_status FROM ontology_property_values "
                "WHERE project_id=:project_id ORDER BY id"
            ),
            {"project_id": project.id},
        ).tuples()
    )


def _contribution_count(session: Session, run: TabularOntologyMaterializationRun) -> int:
    return len(
        session.scalars(
            select(EntityTabularContribution.id).where(
                col(EntityTabularContribution.materialization_run_id) == run.id,
                col(EntityTabularContribution.entity_id).is_not(None),
            )
        ).all()
    )


def _contribution_state(
    session: Session, mapping: TabularOntologyMapping
) -> dict[uuid.UUID, tuple[str, datetime, datetime, uuid.UUID, uuid.UUID]]:
    rows = session.execute(
        text(
            "SELECT id, ctid::text, created_at, updated_at, materialization_run_id, "
            "projection_run_id FROM entity_tabular_contributions WHERE mapping_id=:mapping_id"
        ),
        {"mapping_id": mapping.id},
    ).all()
    return {
        row.id: (
            row[1],
            row.created_at,
            row.updated_at,
            row.materialization_run_id,
            row.projection_run_id,
        )
        for row in rows
    }


def _worker_index_page(session: Session, run: TabularOntologyMaterializationRun) -> list[uuid.UUID]:
    """What the detached property-index worker would page for this run."""

    return property_index_entity_page(
        session, schedule_property_index_run(session, materialization_run=run)
    ).entity_ids


def test_identical_rerun_leaves_unchanged_entities_and_typed_rows_untouched(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table, rows_by_table = _setup(db_session, project, monkeypatch)
    synced_existing_ids: list[uuid.UUID] = []
    real_sync = postprocessing.sync_property_values_for_entity_ids

    def _recording_sync(session: Session, **kwargs: Any) -> int:
        synced_existing_ids.extend(kwargs["entity_ids"])
        return real_sync(session, **kwargs)

    monkeypatch.setattr(postprocessing, "sync_property_values_for_entity_ids", _recording_sync)
    mapping = _row_mode_mapping(db_session, table)
    first_run = _run(db_session, mapping=mapping, table=table, project=project)
    entity_stamps = _entity_stamps(db_session, project)
    typed_rows = _typed_rows(db_session, project)
    typed_row_physical_state = _typed_row_physical_state(db_session, project)
    contribution_state = _contribution_state(db_session, mapping)
    assert _contribution_count(db_session, first_run) == len(_ROWS)
    assert typed_rows[("Duke", "conference")][0] == "ACC"
    assert synced_existing_ids == []

    rerun = _run(db_session, mapping=mapping, table=table, project=project)
    assert rerun.entity_count == len(_ROWS)
    # Physical evidence is mapping-scoped and remains on the last run that
    # changed it. The run scratch ledger records that this rerun observed all
    # rows; rewriting the durable evidence merely to stamp a new run would
    # destroy physical idempotence.
    assert _contribution_count(db_session, rerun) == 0
    assert _contribution_state(db_session, mapping) == contribution_state
    # The rerun also wrote no entity, re-derived no typed rows inline, and left
    # the detached index worker nothing to page.
    assert _entity_stamps(db_session, project) == entity_stamps
    assert _typed_rows(db_session, project) == typed_rows
    assert _typed_row_physical_state(db_session, project) == typed_row_physical_state
    assert synced_existing_ids == []
    assert _worker_index_page(db_session, rerun) == []

    rows_by_table[table.id][0]["conference"] = "Big Ten"
    changed = _run(db_session, mapping=mapping, table=table, project=project)
    assert changed.entity_count == len(_ROWS)
    duke = next(e for e in _entities(db_session, project) if e.canonical_name == "Duke")
    assert synced_existing_ids == [duke.id]
    assert _worker_index_page(db_session, changed) == [duke.id]
    after = _entity_stamps(db_session, project)
    assert after["Duke"] > entity_stamps["Duke"]
    assert {name: stamp for name, stamp in after.items() if name != "Duke"} == {
        name: stamp for name, stamp in entity_stamps.items() if name != "Duke"
    }
    typed_after = _typed_rows(db_session, project)
    assert typed_after[("Duke", "conference")][0] == "Big Ten"
    assert typed_after[("Duke", "conference")][1] > typed_rows[("Duke", "conference")][1]
    assert {key: value for key, value in typed_after.items() if key[0] != "Duke"} == {
        key: value for key, value in typed_rows.items() if key[0] != "Duke"
    }


def test_purged_stale_property_reindexes_an_otherwise_unchanged_entity(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Dropping a property from the mapping purges it after the row loop.

    The row loop sees identical source rows, but the purge rewrites
    ``properties``, so those entities must still reach the typed index
    (inline and on the detached worker) for the stale typed row to go.
    """

    table, _ = _setup(db_session, project, monkeypatch)
    mapping = _row_mode_mapping(db_session, table)
    _run(db_session, mapping=mapping, table=table, project=project)
    assert {key[1] for key in _typed_rows(db_session, project)} == {"conference"}

    mapping.mapping_config = {
        **mapping.mapping_config,
        "property_mappings": [],
        "allow_no_property_mappings": True,
    }
    db_session.add(mapping)
    db_session.commit()
    run = _run(db_session, mapping=mapping, table=table, project=project)
    entities = _entities(db_session, project)
    assert all("conference" not in entity.properties for entity in entities)
    assert _typed_rows(db_session, project) == {}
    assert _worker_index_page(db_session, run) == sorted(entity.id for entity in entities)


def test_identical_rerun_revives_a_plainly_archived_entity(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table, _ = _setup(db_session, project, monkeypatch)
    mapping = _row_mode_mapping(db_session, table)
    _run(db_session, mapping=mapping, table=table, project=project)
    kansas = next(e for e in _entities(db_session, project) if e.canonical_name == "Kansas")
    kansas.archived_at = utcnow()
    db_session.add(kansas)
    db_session.commit()
    stamps = _entity_stamps(db_session, project)

    _run(db_session, mapping=mapping, table=table, project=project)
    db_session.refresh(kansas)
    assert kansas.archived_at is None
    after = _entity_stamps(db_session, project)
    assert after["Kansas"] > stamps["Kansas"]
    assert {n: s for n, s in after.items() if n != "Kansas"} == {
        n: s for n, s in stamps.items() if n != "Kansas"
    }


def test_identical_rerun_keeps_merged_member_archived_and_untouched(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table, _ = _setup(db_session, project, monkeypatch)
    mapping = _row_mode_mapping(db_session, table)
    _run(db_session, mapping=mapping, table=table, project=project)
    by_name = {entity.canonical_name: entity for entity in _entities(db_session, project)}
    canonical = by_name["Duke"]
    member = by_name["North Carolina"]
    baseline = ir.ensure_baseline_entity_graph_revision(
        db_session, tenant_id=project.tenant_id, project_id=project.id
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
            member_entity_id=member.id,
            membership_status="merged",
        )
    )
    db_session.commit()
    ir.activate_entity_graph_revision(
        db_session, revision_id=revision.id, tenant_id=project.tenant_id
    )
    db_session.commit()
    db_session.expire_all()
    db_session.refresh(member)
    assert member.archived_at is not None
    archived_at = member.archived_at
    member_updated_at = member.updated_at

    _run(db_session, mapping=mapping, table=table, project=project)
    db_session.refresh(member)
    assert member.archived_at == archived_at
    assert member.updated_at == member_updated_at


def test_branch_rerun_logs_only_changed_entities(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table, rows_by_table = _setup(db_session, project, monkeypatch)
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Rerun ledger",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()

    def _entity_changes() -> dict[uuid.UUID, tuple[str, datetime]]:
        rows = db_session.scalars(
            select(ProjectBranchChange).where(
                col(ProjectBranchChange.branch_id) == branch.id,
                col(ProjectBranchChange.resource_kind) == "entity",
            )
        ).all()
        return {row.resource_id: (row.change_type, row.updated_at) for row in rows}

    with project_branch_scope(branch.id):
        mapping = _row_mode_mapping(db_session, table)
        _run(db_session, mapping=mapping, table=table, project=project)
        created = _entity_changes()
        assert len(created) == len(_ROWS)
        assert {change for change, _ in created.values()} == {"created"}

        _run(db_session, mapping=mapping, table=table, project=project)
        assert _entity_changes() == created

        rows_by_table[table.id][2]["conference"] = "Big 12 East"
        _run(db_session, mapping=mapping, table=table, project=project)
        kansas = next(e for e in _entities(db_session, project) if e.canonical_name == "Kansas")
        after = _entity_changes()
    # A row the branch created stays "created" until the branch commits it.
    assert after[kansas.id][0] == "created"
    assert after[kansas.id][1] > created[kansas.id][1]
    assert {k: v for k, v in after.items() if k != kansas.id} == {
        k: v for k, v in created.items() if k != kansas.id
    }
