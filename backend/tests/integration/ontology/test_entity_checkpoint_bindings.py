"""Successor checkpoints require live, correctly scoped output evidence."""

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from backend.modules.ontology.tabular_mapping.materialization.entity_checkpoint_retry import (
    _bindings_intact,
    _contiguous,
)


@pytest.fixture
def checkpoint(db_session):
    for statement in (
        "CREATE TEMP TABLE entities (id uuid, project_id uuid, tenant_id uuid, "
        "archived_at timestamptz)",
        "CREATE TEMP TABLE entity_tabular_contributions (id uuid, project_id uuid, "
        "tenant_id uuid, project_branch_id uuid, mapping_id uuid, datatable_id uuid, "
        "entity_id uuid, row_key text)",
        "CREATE TEMP TABLE tabular_materialization_run_entities (run_id uuid, generation uuid, "
        "ordinal bigint, entity_id uuid, contribution_id uuid, row_key text)",
    ):
        db_session.execute(text(statement))
    ids = {
        name: uuid.uuid4()
        for name in (
            "run_id",
            "generation",
            "project_id",
            "tenant_id",
            "branch_id",
            "mapping_id",
            "datatable_id",
            "entity_id",
            "contribution_id",
        )
    }
    db_session.execute(
        text("INSERT INTO entities VALUES (:entity_id,:project_id,:tenant_id,NULL)"), ids
    )
    db_session.execute(
        text(
            "INSERT INTO entity_tabular_contributions VALUES "
            "(:contribution_id,:project_id,:tenant_id,:branch_id,"
            ":mapping_id,:datatable_id,:entity_id,'key')"
        ),
        ids,
    )
    db_session.execute(
        text(
            "INSERT INTO tabular_materialization_run_entities VALUES "
            "(:run_id,:generation,0,:entity_id,:contribution_id,'key')"
        ),
        ids,
    )
    run = SimpleNamespace(
        id=ids["run_id"],
        project_branch_id=ids["branch_id"],
        **{key: ids[key] for key in ("project_id", "tenant_id", "mapping_id", "datatable_id")},
    )
    cursor = SimpleNamespace(scratch_generation=ids["generation"], rows_committed=1)
    yield db_session, run, cursor
    db_session.rollback()


def test_complete_live_checkpoint(checkpoint):
    session, run, cursor = checkpoint
    assert _contiguous(session, run.id, cursor)
    assert _bindings_intact(session, run, cursor)


@pytest.mark.parametrize(
    "mutation",
    [
        "DELETE FROM entities",
        "DELETE FROM entity_tabular_contributions",
        "UPDATE entities SET archived_at=now()",
        "UPDATE entities SET project_id=NULL",
        "UPDATE entities SET tenant_id=NULL",
        "UPDATE entity_tabular_contributions SET project_id=NULL",
        "UPDATE entity_tabular_contributions SET tenant_id=NULL",
        "UPDATE entity_tabular_contributions SET project_branch_id=NULL",
        "UPDATE entity_tabular_contributions SET mapping_id=NULL",
        "UPDATE entity_tabular_contributions SET datatable_id=NULL",
        "UPDATE entity_tabular_contributions SET entity_id=NULL",
        "UPDATE entity_tabular_contributions SET row_key='different'",
    ],
)
def test_missing_or_reassigned_output_rejects_adoption(checkpoint, mutation):
    session, run, cursor = checkpoint
    session.execute(text(mutation))
    assert not _bindings_intact(session, run, cursor)


def test_missing_prefix_rejects_adoption(checkpoint):
    session, run, cursor = checkpoint
    cursor.rows_committed = 2
    assert not _contiguous(session, run.id, cursor)
    cursor.rows_committed = 1
    session.execute(text("UPDATE tabular_materialization_run_entities SET ordinal=1"))
    assert not _contiguous(session, run.id, cursor)
