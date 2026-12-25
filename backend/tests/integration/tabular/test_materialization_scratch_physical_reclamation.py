"""Physical storage reclamation for fully drained materialization scratch."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping import schema_fingerprint
from backend.modules.ontology.tabular_mapping.materialization.scratch_reclamation import (
    reclaim_empty_scratch_storage,
)
from backend.modules.ontology.tabular_mapping.materialization.scratch_tables import (
    SCRATCH_TABLES,
    scratch_physical_bytes,
)

pytestmark = pytest.mark.integration

_TABLE = "tabular_materialization_run_relationship_observations"


def _relation_bytes(session: Session) -> int:
    return int(
        session.execute(
            text("SELECT pg_total_relation_size(CAST(:table_name AS regclass))"),
            {"table_name": _TABLE},
        ).scalar_one()
    )


def _run(session: Session, project: Project) -> TabularOntologyMaterializationRun:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Physical scratch reclaim",
        pg_table_name=f"physical_reclaim_{uuid.uuid4().hex[:12]}",
        columns=[{"name": "id", "type": "TEXT"}],
        row_count=1,
    )
    session.add(table)
    session.flush()
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Physical scratch reclaim",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config={"entity_type": "physical_reclaim", "identity_columns": ["id"]},
    )
    session.add(mapping)
    session.flush()
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint=mapping.schema_fingerprint,
        status="completed",
    )
    session.add(run)
    session.flush()
    return run


def test_reclaim_truncates_only_when_every_scratch_table_is_empty(
    db_session: Session,
    project: Project,
) -> None:
    _run(db_session, project)
    db_session.execute(
        text(
            """
            INSERT INTO tabular_materialization_run_relationship_observations (
                run_id, generation, mapping_id, row_key, relationship_id,
                    branch_scope_id, bundle_id, created_at, updated_at, tenant_id,
                    project_id, source_entity_id, target_entity_id, evidence_id,
                    mapping_ordinal
                )
                SELECT run.id, :generation, run.mapping_id, 'row', :relationship_id,
                       run.project_id, :bundle_id, now(), now(), run.tenant_id,
                       run.project_id, :source_entity_id, :target_entity_id,
                       :evidence_id, 0
            FROM tabular_ontology_materialization_runs run
            LIMIT 1
            """
        ),
        {
            "generation": uuid.uuid4(),
            "relationship_id": uuid.uuid4(),
            "bundle_id": uuid.uuid4(),
            "source_entity_id": uuid.uuid4(),
            "target_entity_id": uuid.uuid4(),
            "evidence_id": uuid.uuid4(),
        },
    )
    db_session.commit()

    assert reclaim_empty_scratch_storage(db_session, minimum_bytes=0) == 0
    assert db_session.execute(text(f"SELECT count(*) FROM {_TABLE}")).scalar_one() == 1

    db_session.execute(text(f"DELETE FROM {_TABLE}"))
    db_session.commit()
    before = _relation_bytes(db_session)
    total_before = scratch_physical_bytes(db_session, tuple(SCRATCH_TABLES.values()))

    reclaimed = reclaim_empty_scratch_storage(db_session, minimum_bytes=0)
    db_session.commit()

    assert reclaimed > 0
    assert reclaimed <= total_before
    assert db_session.execute(text(f"SELECT count(*) FROM {_TABLE}")).scalar_one() == 0
    assert _relation_bytes(db_session) < before


def test_reclaim_skips_below_physical_threshold(db_session: Session) -> None:
    assert reclaim_empty_scratch_storage(db_session, minimum_bytes=10**15) == 0


def test_reclaim_skips_when_scratch_table_is_busy(db_session: Session) -> None:
    bind = db_session.get_bind().engine
    with Session(bind) as locker:
        locker.execute(text(f"LOCK TABLE {_TABLE} IN ACCESS SHARE MODE"))
        with Session(bind) as reclaimer:
            assert reclaim_empty_scratch_storage(reclaimer, minimum_bytes=0) == 0
            reclaimer.rollback()
        locker.rollback()
