"""Reading only the changed rows must not wait on the run's own lifecycle row."""

from __future__ import annotations

import uuid

import pandas as pd
import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.tables.transactions import commit_snapshot, commit_upsert
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.ontology import tabular_mapping
from backend.modules.ontology.tabular_mapping.materialization import native_store, selected_source
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _columns,
    _datatable,
    _mapping,
    _seed_ontology,
)
from backend.tests.integration.tabular.test_materialization_preparation_progress_lock import (
    committed_project,  # noqa: F401 - real connections, so locks are real
)

pytestmark = pytest.mark.integration

_SMALL = 32 * 1024 * 1024


def test_changed_rows_are_read_with_the_run_row_unlocked(
    engine,
    committed_project,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    session, project = committed_project
    storage = LocalFilesystemBackend(tmp_path / "objects")
    monkeypatch.setattr(
        "backend.modules.object_storage.factory.get_object_storage", lambda: storage
    )
    for module, name in (
        (selected_source, "_RESERVE_BYTES"),
        (selected_source, "_MAX_BYTES"),
        (native_store, "_FREE_SPACE_RESERVE_BYTES"),
        (native_store, "_MIN_SCRATCH_BYTES"),
    ):
        monkeypatch.setattr(module, name, _SMALL)
    _seed_ontology(
        session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["account"]
    )
    table = _datatable(
        session,
        project,
        name="Edited accounts",
        columns=_columns("account_id", "name"),
        pk_columns=["account_id"],
        row_count=0,
    )
    mapping = _mapping(
        session,
        table,
        entity_type="account",
        identity_columns=["account_id"],
        name_column="name",
    )
    session.commit()

    def commit(function, rows, **options) -> None:
        function(
            session,
            datatable_id=table.id,
            df=pd.DataFrame(rows),
            schema_snapshot=table.columns,
            idempotency_key=str(uuid.uuid4()),
            committed_by=None,
            downstream_policy="manual",
            **options,
        )
        session.commit()
        session.refresh(table)

    def load(progress=None) -> TabularOntologyMaterializationRun:
        run = TabularOntologyMaterializationRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            mapping_id=mapping.id,
            datatable_id=table.id,
            schema_fingerprint=mapping.schema_fingerprint,
            source_transaction_id=table.live_transaction_id,
            actor_id=project.owner_id,
            execution_options={},
            status="running",
        )
        session.add(run)
        session.commit()
        run_id = run.id
        result = tabular_mapping.materialize_tabular_ontology_mapping(
            session,
            mapping=mapping,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=project.owner_id,
            existing_run=run,
            phase_checkpoint=session.commit,
            progress_callback=progress and (lambda *report: progress(run_id, *report)),
        )
        session.commit()
        assert result.status == "completed", result.failures
        return result

    commit(commit_snapshot, [{"account_id": f"a-{n}", "name": f"Acme {n}"} for n in range(5)])
    load()
    commit(commit_upsert, [{"account_id": "a-1", "name": "Acme new"}], key_columns=["account_id"])

    reads = 0

    def progress(run_id: uuid.UUID, stage: str, *_counts) -> None:
        nonlocal reads
        if stage != "reading_rows":
            return
        # The lock a progress update takes. Index rows that point at the run hold
        # only a key share, which does not block it.
        with Session(engine) as independent:
            independent.execute(
                text(
                    "SELECT id FROM tabular_ontology_materialization_runs "
                    "WHERE id = :run_id FOR NO KEY UPDATE NOWAIT"
                ),
                {"run_id": run_id},
            ).one()
        reads += 1

    try:
        changed = load(progress)
    finally:
        # The shared fixture deletes the user, whom these events and links name.
        session.rollback()
        session.execute(
            text("DELETE FROM domain_events WHERE actor_id = :id"), {"id": project.owner_id}
        )
        session.execute(
            text("DELETE FROM asset_edges WHERE created_by = :id"), {"id": project.owner_id}
        )
        session.commit()
    assert changed.execution_options["input_delta"]["selection_mode"] == "direct_identities"
    assert reads > 1
