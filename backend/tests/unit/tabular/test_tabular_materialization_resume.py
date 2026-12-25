"""Attempt-level resume of the materialization row loop, end to end.

A killed worker's run requeues as the SAME run row; before the resume cursor
every attempt restarted from row zero. These tests run the REAL projection
chain (no monkeypatched runner) with a phase checkpoint that commits like the
worker's fence and then dies mid-run, then re-dispatch the same run and prove:

- the resumed attempt skips exactly the committed prefix;
- stale cleanup does NOT archive the skipped rows' entities (the
  accumulator-rebuild correctness this feature hinges on);
- retry hygiene holds: one contribution per row key, all stamped with the
  final attempt's projection run;
- the final counts equal an uninterrupted run's;
- a stream fingerprint change or a reordered stream forces the full restart.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session, col, select

import backend.modules.ontology.tabular_mapping as tabular_mapping
import backend.modules.ontology.tabular_mapping.materialization.core as materialization_core
import backend.modules.ontology.tabular_mapping.materialization.rows as materialization_rows
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.identity_resolution import IdentityNamespace
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.knowledge.tabular_relationship_bundles import TabularRelationshipBundle
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularMaterializationRunCursor,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping import schema_fingerprint
from backend.modules.ontology.tabular_mapping.materialization.row_errors import RowDataError
from backend.tests.integration.tabular.test_tabular_materialization_provenance_modes import (
    _columns,
    _datatable,
    _patch_rows,
    _seed_entity_type,
)
from backend.tests.integration.tabular.test_tabular_materialization_relationship_row_mode import (
    _custom_mapping,
    _seed_relationship_type,
)
from backend.tests.integration.tabular.test_tabular_time_series_relationships import (
    _install_native_sql_helpers,  # noqa: F401
)
from backend.tests.support.row_stream_helpers import fake_open_row_stream

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("native_scratch_for_small_tests")]


class _WorkerKilled(RuntimeError):
    """Stands in for SIGKILL landing between two fenced phase commits."""


class _FencedCheckpoint:
    """The worker's phase commit reduced to what resume depends on.

    Commits with ORM expiry suppressed, exactly like
    ``backend.workers.tabular_materialization``'s fenced checkpoint; when
    ``kill_after`` is set, the following checkpoint dies BEFORE committing,
    so its batch rolls back and the durable state is the committed prefix.
    """

    def __init__(
        self,
        session: Session,
        *,
        kill_after: int | None = None,
        mapping_id: uuid.UUID | None = None,
    ) -> None:
        self.session = session
        self.mapping_id = mapping_id
        self.kill_after = kill_after
        self.calls = 0
        self.last_rows = 0

    def __call__(self) -> None:
        assert self.mapping_id is not None
        cursor = self.session.scalars(
            select(TabularMaterializationRunCursor)
            .join(
                TabularOntologyMaterializationRun,
                TabularOntologyMaterializationRun.id == TabularMaterializationRunCursor.run_id,
            )
            .where(TabularOntologyMaterializationRun.mapping_id == self.mapping_id)
            .order_by(col(TabularMaterializationRunCursor.updated_at).desc())
        ).first()
        if cursor is not None and cursor.rows_committed > self.last_rows:
            self.calls += 1
            self.last_rows = cursor.rows_committed
        if self.kill_after is not None and self.calls > self.kill_after:
            raise _WorkerKilled(f"killed at phase commit {self.calls}")
        prior_expire = self.session.expire_on_commit
        self.session.expire_on_commit = False
        try:
            self.session.commit()
        finally:
            self.session.expire_on_commit = prior_expire


_ROWS = [
    {"probe_id": f"p{index}", "probe_name": f"Probe {index}", "role": f"role-{index}"}
    for index in range(6)
]


def _mapping_fixture(
    db_session: Session, project: Project, *, suffix: str
) -> tuple[DataTable, TabularOntologyMapping]:
    entity_type = f"resume_probe{suffix.replace('-', '_')}"
    namespace = f"resume_probe_id{suffix.replace('-', '_')}"
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=entity_type,
            display_name=f"Resume Probe {suffix}",
            properties=[],
        )
    )
    db_session.add(
        IdentityNamespace(
            tenant_id=project.tenant_id,
            name=namespace,
            display_name=f"Resume probe ID {suffix}",
            value_kind="string",
            active=True,
            metadata_json={},
        )
    )
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=f"ResumeProbe{suffix}",
        pg_table_name=f"test_resume_probe{suffix.replace('-', '_')}",
        source_path=f"test://resume-probe{suffix}",
        source_filename="probe.csv",
        columns=[
            {"name": "probe_id", "type": "TEXT"},
            {"name": "probe_name", "type": "TEXT"},
            {"name": "role", "type": "TEXT"},
        ],
        row_count=len(_ROWS),
    )
    db_session.add(table)
    db_session.commit()
    mapping = TabularOntologyMapping(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        datatable_id=table.id,
        version=1,
        status="active",
        name=f"Resume Probe{suffix}",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config={
            "entity_type": entity_type,
            "display_name": f"Resume Probe {suffix}",
            "identity_columns": ["probe_id"],
            "name_column": "probe_name",
            "property_mappings": [{"column": "role", "property": "role", "type": "string"}],
            "relationship_mappings": [],
            "schema_fingerprint": schema_fingerprint(table),
            "aggregation": "row_per_entity",
            "identity_resolution": {
                "strategy": "deterministic_only",
                "identifier_claims": [
                    {
                        "namespace": namespace,
                        "column": "probe_id",
                        "role": "entity_unique",
                    }
                ],
            },
        },
    )
    db_session.add(mapping)
    db_session.commit()
    return table, mapping


def _materialize(
    db_session: Session,
    *,
    table: DataTable,
    mapping: TabularOntologyMapping,
    rows: list[dict[str, Any]],
    checkpoint: _FencedCheckpoint,
    existing_run: TabularOntologyMaterializationRun | None = None,
) -> TabularOntologyMaterializationRun:
    project = db_session.get(Project, table.project_id)
    assert project is not None
    checkpoint.mapping_id = mapping.id
    original_stream = tabular_mapping.open_row_stream
    tabular_mapping.open_row_stream = fake_open_row_stream(rows, batch_size=3)
    try:
        return tabular_mapping.materialize_tabular_ontology_mapping(
            db_session,
            mapping=mapping,
            datatable=table,
            tenant_id=table.tenant_id,
            actor_id=project.owner_id,
            allow_stale_schema=True,
            existing_run=existing_run,
            phase_checkpoint=checkpoint,
        )
    finally:
        tabular_mapping.open_row_stream = original_stream


def _kill_first_attempt(
    db_session: Session,
    *,
    table: DataTable,
    mapping: TabularOntologyMapping,
    kill_after: int,
) -> TabularOntologyMaterializationRun:
    with pytest.raises(_WorkerKilled):
        _materialize(
            db_session,
            table=table,
            mapping=mapping,
            rows=_ROWS,
            checkpoint=_FencedCheckpoint(db_session, kill_after=kill_after),
        )
    db_session.rollback()
    db_session.expire_all()
    run = db_session.scalars(
        select(TabularOntologyMaterializationRun).where(
            col(TabularOntologyMaterializationRun.mapping_id) == mapping.id
        )
    ).one()
    return run


@pytest.fixture
def small_batches(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two rows per drain so a six-row table crosses three phase commits."""

    monkeypatch.setattr(materialization_core, "DEFAULT_ROW_WRITE_BATCH_SIZE", 2)


@pytest.fixture
def row_calls(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Every row index the row loop actually materializes."""

    calls: list[int] = []
    original = materialization_rows._materialize_one_row

    def counting(*args: Any, **kwargs: Any) -> None:
        calls.append(kwargs["row_index"])
        return original(*args, **kwargs)

    monkeypatch.setattr(materialization_rows, "_materialize_one_row", counting)
    return calls


def _contribution_rows(db_session: Session, run_id: uuid.UUID) -> list[EntityTabularContribution]:
    return list(
        db_session.scalars(
            select(EntityTabularContribution).where(
                col(EntityTabularContribution.materialization_run_id) == run_id
            )
        )
    )


def test_a_killed_run_resumes_past_its_committed_prefix(
    db_session: Session,
    project: Project,
    small_batches: None,
    row_calls: list[int],
) -> None:
    table, mapping = _mapping_fixture(db_session, project, suffix="-resume")
    run = _kill_first_attempt(db_session, table=table, mapping=mapping, kill_after=2)

    # The cursor says exactly what the two committed drains fed the loop.
    cursor = db_session.get(TabularMaterializationRunCursor, run.id)
    assert cursor is not None
    assert cursor.rows_committed == 4
    assert cursor.batch_seq == 2
    assert cursor.identifier_claim_count == 4
    assert row_calls == [0, 1, 2, 3, 4, 5]
    prefix_entity_ids = {
        contribution.entity_id for contribution in _contribution_rows(db_session, run.id)
    }
    assert len(prefix_entity_ids) == 4

    row_calls.clear()
    completed = _materialize(
        db_session,
        table=table,
        mapping=mapping,
        rows=_ROWS,
        checkpoint=_FencedCheckpoint(db_session),
        existing_run=run,
    )
    db_session.commit()

    # The resumed attempt materialized ONLY the rows past the prefix.
    assert row_calls == [4, 5]
    assert completed.status == "completed", completed.failures
    assert completed.row_count == len(_ROWS)
    assert completed.entity_count == len(_ROWS)
    projection = db_session.scalars(
        select(OntologyProjectionRun).where(
            OntologyProjectionRun.metadata_json["tabular_materialization_run_id"].astext
            == str(run.id)
        )
    ).one()
    assert projection.metadata_json["identifier_claim_count"] == len(_ROWS)

    # The accumulator rebuild held: stale cleanup ran over the prior
    # attempt's contributions and archived NOTHING, prefix included.
    db_session.expire_all()
    entities = list(db_session.scalars(select(Entity).where(col(Entity.project_id) == project.id)))
    probe_entities = [entity for entity in entities if entity.canonical_name.startswith("Probe ")]
    assert len(probe_entities) == len(_ROWS)
    assert all(entity.archived_at is None for entity in probe_entities)
    assert prefix_entity_ids <= {entity.id for entity in probe_entities}

    # Retry hygiene: one contribution per row key, every row stamped with the
    # resumed attempt's projection run (the prefix was re-stamped, not
    # deleted as another attempt's stale output).
    contributions = _contribution_rows(db_session, run.id)
    assert len(contributions) == len(_ROWS)
    assert len({contribution.row_key for contribution in contributions}) == len(_ROWS)
    assert len({contribution.projection_run_id for contribution in contributions}) == 1

    # The cursor died with the run's completion.
    assert db_session.get(TabularMaterializationRunCursor, run.id) is None


def test_resumed_totals_match_an_uninterrupted_run(
    db_session: Session,
    project: Project,
    small_batches: None,
) -> None:
    table, mapping = _mapping_fixture(db_session, project, suffix="-resumed")
    run = _kill_first_attempt(db_session, table=table, mapping=mapping, kill_after=1)
    resumed = _materialize(
        db_session,
        table=table,
        mapping=mapping,
        rows=_ROWS,
        checkpoint=_FencedCheckpoint(db_session),
        existing_run=run,
    )
    db_session.commit()

    control_table, control_mapping = _mapping_fixture(db_session, project, suffix="-control")
    control = _materialize(
        db_session,
        table=control_table,
        mapping=control_mapping,
        rows=_ROWS,
        checkpoint=_FencedCheckpoint(db_session),
    )
    db_session.commit()

    assert resumed.status == control.status == "completed"
    assert resumed.row_count == control.row_count
    assert resumed.entity_count == control.entity_count
    assert resumed.relationship_count == control.relationship_count
    assert resumed.failed_row_count == control.failed_row_count
    assert len(_contribution_rows(db_session, resumed.id)) == len(
        _contribution_rows(db_session, control.id)
    )


def test_bundled_direct_relationships_resume_after_entity_prefix(
    db_session: Session,
    project: Project,
    small_batches: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LODGE_TABULAR_RELATIONSHIP_LEDGER_MODE", "bundled")
    _seed_entity_type(db_session, project, "resume_account")
    _seed_entity_type(db_session, project, "resume_contact")
    _seed_relationship_type(
        db_session,
        project,
        name="resume_contact_at_account",
        from_entity_type="resume_contact",
        to_entity_type="resume_account",
    )
    account_table = _datatable(
        db_session,
        project,
        name="Resume accounts",
        columns=_columns("account_id", "account_name"),
        pk_columns=["account_id"],
        row_count=len(_ROWS),
    )
    contact_table = _datatable(
        db_session,
        project,
        name="Resume contacts",
        columns=_columns("contact_id", "account_id", "contact_name"),
        pk_columns=["contact_id"],
        row_count=len(_ROWS),
    )
    account_mapping = _custom_mapping(
        db_session,
        account_table,
        {
            "entity_type": "resume_account",
            "identity_columns": ["account_id"],
            "name_column": "account_name",
            "property_mappings": [],
            "relationship_mappings": [],
            "schema_fingerprint": schema_fingerprint(account_table),
            "property_provenance_mode": "row",
        },
    )
    contact_mapping = _custom_mapping(
        db_session,
        contact_table,
        {
            "entity_type": "resume_contact",
            "identity_columns": ["contact_id"],
            "name_column": "contact_name",
            "property_mappings": [],
            "relationship_mappings": [
                {
                    "relationship_type": "resume_contact_at_account",
                    "source_columns": ["account_id"],
                    "target_mapping_id": str(account_mapping.id),
                    "target_identity_columns": ["account_id"],
                    "target_entity_type": "resume_account",
                }
            ],
            "schema_fingerprint": schema_fingerprint(contact_table),
            "property_provenance_mode": "row",
        },
    )
    account_rows = [
        {"account_id": f"a{index}", "account_name": f"Account {index}"}
        for index in range(len(_ROWS))
    ]
    contact_rows = [
        {
            "contact_id": f"c{index}",
            "account_id": f"a{index}",
            "contact_name": f"Contact {index}",
        }
        for index in range(len(_ROWS))
    ]
    _patch_rows(
        monkeypatch,
        {account_table.id: account_rows, contact_table.id: contact_rows},
    )
    account_run = tabular_mapping.materialize_tabular_ontology_mapping(
        db_session,
        mapping=account_mapping,
        datatable=account_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    assert account_run.status == "completed"
    db_session.commit()

    with pytest.raises(_WorkerKilled):
        tabular_mapping.materialize_tabular_ontology_mapping(
            db_session,
            mapping=contact_mapping,
            datatable=contact_table,
            tenant_id=project.tenant_id,
            actor_id=project.owner_id,
            phase_checkpoint=_FencedCheckpoint(
                db_session, kill_after=1, mapping_id=contact_mapping.id
            ),
        )
    db_session.rollback()
    db_session.expire_all()
    run = db_session.scalars(
        select(TabularOntologyMaterializationRun).where(
            col(TabularOntologyMaterializationRun.mapping_id) == contact_mapping.id
        )
    ).one()
    assert not list(
        db_session.scalars(
            select(TabularRelationshipBundle).where(
                col(TabularRelationshipBundle.mapping_id) == contact_mapping.id
            )
        )
    )
    prefix = db_session.execute(
        text(
            "SELECT row_key, bundle_id, projection_run_id, relationship_projection_run_id "
            "FROM tabular_materialization_run_relationship_observations WHERE run_id = :run_id"
        ),
        {"run_id": run.id},
    ).all()
    # Native relationships are emitted after the complete entity dimension.
    assert prefix == []
    prefix_ids = {row.id for row in _contribution_rows(db_session, run.id)}
    assert len(prefix_ids) == 2

    completed = tabular_mapping.materialize_tabular_ontology_mapping(
        db_session,
        mapping=contact_mapping,
        datatable=contact_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        existing_run=run,
        phase_checkpoint=_FencedCheckpoint(db_session, mapping_id=contact_mapping.id),
    )
    db_session.commit()
    bundles = list(
        db_session.scalars(
            select(TabularRelationshipBundle).where(
                col(TabularRelationshipBundle.mapping_id) == contact_mapping.id
            )
        )
    )
    assert completed.status == "completed", completed.failures
    assert len(bundles) == len(contact_rows)
    assert all(len(bundle.relationship_ids) == 1 for bundle in bundles)
    assert prefix_ids <= {row.id for row in _contribution_rows(db_session, run.id)}
    assert len({bundle.projection_run_id for bundle in bundles}) == 1
    assert all(bundle.relationship_projection_run_id is not None for bundle in bundles)


def test_self_referential_forward_edge_survives_resume(
    db_session: Session,
    project: Project,
    small_batches: None,
    row_calls: list[int],
) -> None:
    """A forward edge held only in RAM at the first commit is rebuilt."""

    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="resume_staff",
            display_name="Resume Staff",
            properties=[],
        )
    )
    db_session.add(
        RelationshipTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="reports_to_resume",
            display_name="Reports to",
            from_entity_type="resume_staff",
            to_entity_type="resume_staff",
            cardinality="many_to_many",
            properties=[],
        )
    )
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Resume staff",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[
            {"name": "staff_id", "type": "TEXT"},
            {"name": "name", "type": "TEXT"},
            {"name": "manager_id", "type": "TEXT"},
        ],
        row_count=6,
    )
    db_session.add(table)
    db_session.flush()
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Resume staff mapping",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config={
            "entity_type": "resume_staff",
            "identity_columns": ["staff_id"],
            "name_column": "name",
            "property_mappings": [],
            "relationship_mappings": [
                {
                    "relationship_type": "reports_to_resume",
                    "source_columns": ["manager_id"],
                    "target_datatable_id": str(table.id),
                    "target_identity_columns": ["staff_id"],
                    "target_entity_type": "resume_staff",
                }
            ],
            "schema_fingerprint": schema_fingerprint(table),
            "aggregation": "row_per_entity",
            "property_provenance_mode": "row",
        },
    )
    db_session.add(mapping)
    db_session.commit()
    rows = [
        {"staff_id": "S2", "name": "Report", "manager_id": "S5"},
        {"staff_id": "S1", "name": "Root", "manager_id": ""},
        {"staff_id": "S3", "name": "Peer 3", "manager_id": "S1"},
        {"staff_id": "S4", "name": "Peer 4", "manager_id": "S1"},
        {"staff_id": "S5", "name": "Manager", "manager_id": "S1"},
        {"staff_id": "S6", "name": "Peer 6", "manager_id": "S5"},
    ]

    with pytest.raises(_WorkerKilled):
        _materialize(
            db_session,
            table=table,
            mapping=mapping,
            rows=rows,
            checkpoint=_FencedCheckpoint(db_session, kill_after=1),
        )
    db_session.rollback()
    db_session.expire_all()
    run = db_session.scalars(
        select(TabularOntologyMaterializationRun).where(
            col(TabularOntologyMaterializationRun.mapping_id) == mapping.id
        )
    ).one()
    cursor = db_session.get(TabularMaterializationRunCursor, run.id)
    assert cursor is not None and cursor.rows_committed == 2

    row_calls.clear()
    completed = _materialize(
        db_session,
        table=table,
        mapping=mapping,
        rows=rows,
        checkpoint=_FencedCheckpoint(db_session),
        existing_run=run,
    )
    db_session.commit()

    assert completed.status == "completed", completed.failures
    assert row_calls == [2, 3, 4, 5]
    names_by_id = {
        entity.id: entity.canonical_name
        for entity in db_session.scalars(select(Entity).where(col(Entity.project_id) == project.id))
    }
    edges = {
        (names_by_id[edge.from_entity_id], names_by_id[edge.to_entity_id])
        for edge in db_session.scalars(
            select(EntityRelationship).where(
                col(EntityRelationship.project_id) == project.id,
                col(EntityRelationship.relationship_type) == "reports_to_resume",
            )
        )
    }
    assert ("Report", "Manager") in edges
    relationship_contributions = list(
        db_session.scalars(
            select(OntologyRelationshipContribution).where(
                col(OntologyRelationshipContribution.project_id) == project.id,
                col(OntologyRelationshipContribution.projector_id).contains(str(mapping.id)),
            )
        )
    )
    assert len(relationship_contributions) == len(edges)
    assert len({row.projection_run_id for row in relationship_contributions}) == 1
    final_projection_run = db_session.get(
        OntologyProjectionRun,
        relationship_contributions[0].projection_run_id,
    )
    assert final_projection_run is not None
    assert final_projection_run.status == "completed"
    assert final_projection_run.metadata_json["tabular_materialization_run_id"] == str(completed.id)
    assert not list(
        db_session.scalars(
            select(EntityTabularContribution).where(
                col(EntityTabularContribution.mapping_id) == mapping.id,
                col(EntityTabularContribution.relationship_id).is_not(None),
            )
        )
    )


@pytest.mark.parametrize("changed_contract", ["mapping", "target_identity_types"])
def test_a_stream_fingerprint_change_forces_the_full_restart(
    db_session: Session,
    project: Project,
    small_batches: None,
    row_calls: list[int],
    monkeypatch: pytest.MonkeyPatch,
    changed_contract: str,
) -> None:
    table, mapping = _mapping_fixture(db_session, project, suffix="-fpr")
    from backend.modules.ontology.tabular_mapping.materialization import resume

    current_contract = resume.OUTPUT_SCRATCH_CONTRACT
    if changed_contract == "target_identity_types":
        monkeypatch.setattr(resume, "OUTPUT_SCRATCH_CONTRACT", "exact_contributions_v1")
    run = _kill_first_attempt(db_session, table=table, mapping=mapping, kill_after=1)
    assert db_session.get(TabularMaterializationRunCursor, run.id) is not None

    # A deploy changing target identity semantics invalidates old output prefixes.
    monkeypatch.setattr(resume, "OUTPUT_SCRATCH_CONTRACT", current_contract)
    if changed_contract == "mapping":
        mapping.version += 1
    db_session.add(mapping)
    db_session.commit()

    row_calls.clear()
    completed = _materialize(
        db_session,
        table=table,
        mapping=mapping,
        rows=_ROWS,
        checkpoint=_FencedCheckpoint(db_session),
        existing_run=run,
    )
    db_session.commit()

    assert row_calls == [0, 1, 2, 3, 4, 5], "a rejected cursor must restart from row zero"
    assert completed.status == "completed"
    contributions = _contribution_rows(db_session, run.id)
    assert len(contributions) == len(_ROWS)
    assert len({contribution.projection_run_id for contribution in contributions}) == 1
    assert db_session.get(TabularMaterializationRunCursor, run.id) is None


def test_a_reordered_stream_fails_the_order_guard(
    db_session: Session,
    project: Project,
    small_batches: None,
    row_calls: list[int],
) -> None:
    """Same fingerprint, different order: skipping N rows would attach the
    prefix to the wrong identities, so the head-key checksum must refuse."""

    table, mapping = _mapping_fixture(db_session, project, suffix="-ord")
    run = _kill_first_attempt(db_session, table=table, mapping=mapping, kill_after=1)

    row_calls.clear()
    completed = _materialize(
        db_session,
        table=table,
        mapping=mapping,
        rows=list(reversed(_ROWS)),
        checkpoint=_FencedCheckpoint(db_session),
        existing_run=run,
    )
    db_session.commit()

    assert row_calls == [0, 1, 2, 3, 4, 5]
    assert completed.status == "completed"
    assert completed.entity_count == len(_ROWS)


def test_resumed_failure_prefix_preserves_counters_and_samples(
    db_session: Session,
    project: Project,
    small_batches: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table, mapping = _mapping_fixture(db_session, project, suffix="-failure")
    original = materialization_rows._materialize_one_row

    def fail_second(*args: Any, **kwargs: Any) -> None:
        if kwargs["row_index"] == 1:
            raise RowDataError("deliberate prefix failure")
        original(*args, **kwargs)

    monkeypatch.setattr(materialization_rows, "_materialize_one_row", fail_second)
    run = _kill_first_attempt(db_session, table=table, mapping=mapping, kill_after=1)
    cursor = db_session.get(TabularMaterializationRunCursor, run.id)
    assert cursor is not None
    assert cursor.failure_count == 1
    assert cursor.identifier_claim_count == 1
    assert cursor.failure_samples == [{"row_index": 1, "error": "deliberate prefix failure"}]

    completed = _materialize(
        db_session,
        table=table,
        mapping=mapping,
        rows=_ROWS,
        checkpoint=_FencedCheckpoint(db_session),
        existing_run=run,
    )
    db_session.commit()

    assert completed.status == "completed_with_errors"
    assert completed.failed_row_count == 1
    projection = db_session.scalars(
        select(OntologyProjectionRun).where(
            OntologyProjectionRun.metadata_json["tabular_materialization_run_id"].astext
            == str(run.id)
        )
    ).one()
    assert projection.metadata_json["identifier_claim_count"] == len(_ROWS) - 1
    assert completed.failures == [{"row_index": 1, "error": "deliberate prefix failure"}]
