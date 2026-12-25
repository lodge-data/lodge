"""Queued materializations attribute historical reads to their admitted source."""

import shutil
import uuid
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from sqlalchemy import inspect
from sqlmodel import Session, select

import backend.modules.ontology.tabular_mapping as tabular_mapping
from backend.models.assets.materializations import AssetMaterialization
from backend.models.knowledge.identity_resolution_identity import EntityIdentifierClaim
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.tables.data_tables import DataTable
from backend.models.tables.files import DataTableFile
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.ontology.tabular_mapping.materialization.source_snapshot import (
    materialization_source_snapshot,
)
from backend.tests.unit.tabular.test_tabular_materialization_resume import (
    _ROWS,
    _install_native_sql_helpers,  # noqa: F401
    _mapping_fixture,
)

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("native_scratch_for_small_tests")]


@pytest.mark.usefixtures("acting_admin")
@pytest.mark.parametrize("property_mode", ["row", "property"])
@pytest.mark.parametrize(
    "projection_state", ["new", "valid", "wrong_transaction", "wrong_materialization"]
)
def test_queued_source_a_keeps_all_evidence_at_a_after_table_advances(
    db_session: Session,
    project,
    monkeypatch: pytest.MonkeyPatch,
    property_mode: str,
    tmp_path,
    projection_state: str,
) -> None:
    table, mapping = _mapping_fixture(db_session, project, suffix=f"-pin-{property_mode}")
    mapping.mapping_config = {**mapping.mapping_config, "property_provenance_mode": property_mode}
    original_columns = deepcopy(table.columns)
    transaction_a, transaction_b = uuid.uuid4(), uuid.uuid4()
    for transaction_id in (transaction_a, transaction_b):
        db_session.add(
            DataTableTransaction(
                id=transaction_id,
                tenant_id=table.tenant_id,
                datatable_id=table.id,
                transaction_type="snapshot",
                parquet_object_key=f"test/{transaction_id}.parquet",
                row_count=len(_ROWS),
                effective_row_count=len(_ROWS),
                committed_at=datetime.now(timezone.utc),
                schema_snapshot=original_columns,
                idempotency_key=str(transaction_id),
            )
        )
    db_session.flush()
    event_a = AssetMaterialization(
        asset_kind="datatable",
        asset_id=table.id,
        project_id=table.project_id,
        tenant_id=table.tenant_id,
        metadata_json={"transaction_id": str(transaction_a)},
    )
    db_session.add(event_a)
    db_session.add(
        AssetMaterialization(
            asset_kind="datatable",
            asset_id=table.id,
            project_id=table.project_id,
            tenant_id=table.tenant_id,
            metadata_json={"transaction_id": str(transaction_b)},
        )
    )
    table.live_transaction_id = transaction_b
    table.columns = [*original_columns, {"name": "new_column_b", "type": "TEXT"}]
    db_session.add(table)
    db_session.add(mapping)
    run = TabularOntologyMaterializationRun(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        source_transaction_id=transaction_a,
        schema_fingerprint=mapping.schema_fingerprint,
        status="running",
        execution_options={"force_rebuild": True},
        actor_id=project.owner_id,
    )
    db_session.add(run)
    source_file = DataTableFile(
        tenant_id=table.tenant_id,
        project_branch_id=table.project_branch_id,
        datatable_id=table.id,
        content="data",
        parquet_object_key="source-a",
        row_count=len(_ROWS),
        begin_transaction_id=transaction_a,
    )
    db_session.add(source_file)
    db_session.commit()
    snapshot = materialization_source_snapshot(db_session, datatable=table, run=run)
    assert inspect(snapshot).transient
    assert inspect(snapshot) is not inspect(table)
    assert snapshot.columns == original_columns
    assert snapshot.live_transaction_id == transaction_a
    prior_projection = None
    if projection_state != "new":
        from backend.modules.ontology.tabular_mapping.materialization.projection import (
            start_tabular_materialization_projection,
        )

        prior_projection, _, _ = start_tabular_materialization_projection(
            db_session,
            mapping=mapping,
            datatable=snapshot,
            run=run,
            validation_entity_type=mapping.mapping_config["entity_type"],
            tenant_id=table.tenant_id,
            actor_id=project.owner_id,
            context={},
            projection_policy_id=None,
            projection_trigger_kind=None,
            projection_stage_statuses=None,
            projection_metadata=None,
        )
        if projection_state == "wrong_transaction":
            prior_projection.metadata_json = {
                **prior_projection.metadata_json,
                "source_transaction_id": str(transaction_b),
            }
        elif projection_state == "wrong_materialization":
            prior_projection.source_materialization_id = None
        db_session.add(prior_projection)
        db_session.commit()
    reads = []

    import backend.core.tables.duckdb.arrow_stream as arrow_stream
    import backend.core.tables.storage.parquet as parquet_storage
    from backend.core.tables.storage.tiered_read import open_row_stream

    parquet_path = tmp_path / "source-a.parquet"
    pq.write_table(pa.Table.from_pylist(_ROWS), parquet_path)

    def source_files(session, source_table, transaction_id):
        assert transaction_id == transaction_a
        return [source_file]

    def fetch(key, destination, **kwargs):
        shutil.copyfile(parquet_path, destination)
        return parquet_path.stat().st_size

    monkeypatch.setattr(arrow_stream, "_resolve_active_files", source_files)
    monkeypatch.setattr(parquet_storage, "fetch_parquet_blob_to_path", fetch)

    @contextmanager
    def read_pinned(*args, **kwargs):
        assert args[1].columns == original_columns
        assert args[1].live_transaction_id == transaction_a
        reads.append(kwargs["transaction_id"])
        assert kwargs["transaction_id"] == transaction_a
        with open_row_stream(*args, **kwargs) as stream:
            assert "new_column_b" not in stream.columns
            observed = [row for batch in stream.iter_batches() for row in batch]
            assert observed == _ROWS
            yield stream

    monkeypatch.setattr(tabular_mapping, "open_row_stream", read_pinned)
    completed = tabular_mapping.materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=table.tenant_id,
        actor_id=project.owner_id,
        existing_run=run,
        include_inferred_relationships=False,
    )
    db_session.commit()
    assert completed.status == "completed", completed.failures
    # The unchanged-input comparison and the row load both read the pinned snapshot.
    assert set(reads) == {transaction_a}
    contributions = list(
        db_session.exec(
            select(EntityTabularContribution).where(
                EntityTabularContribution.materialization_run_id == run.id,
            )
        ).all()
    )
    assert len(contributions) == len(_ROWS)
    assert {row.source_transaction_id for row in contributions} == {transaction_a}
    claims = list(
        db_session.exec(
            select(EntityIdentifierClaim).where(
                EntityIdentifierClaim.entity_tabular_contribution_id.in_(
                    [r.id for r in contributions]
                ),
            )
        ).all()
    )
    assert len(claims) == len(_ROWS)
    assert {row.source_locator["transaction_id"] for row in claims} == {str(transaction_a)}
    projections = list(
        db_session.exec(
            select(OntologyProjectionRun).where(
                OntologyProjectionRun.metadata_json["tabular_materialization_run_id"].astext
                == str(run.id),
            )
        ).all()
    )
    if prior_projection is not None:
        if projection_state == "valid":
            assert len(projections) == 1
            assert projections[0].id == prior_projection.id
        else:
            assert prior_projection.status == "failed"
            projections = [row for row in projections if row.id != prior_projection.id]
    assert projections
    assert {row.source_materialization_id for row in projections} == {event_a.id}
    assert {row.metadata_json["source_transaction_id"] for row in projections} == {
        str(transaction_a)
    }
    provenance = list(
        db_session.exec(
            select(OntologyPropertyProvenance).where(
                OntologyPropertyProvenance.entity_tabular_contribution_id.in_(
                    [r.id for r in contributions]
                ),
            )
        ).all()
    )
    if property_mode == "property":
        assert provenance
    assert {row.source_transaction_id for row in provenance} <= {transaction_a}
    db_session.expire(table)
    assert db_session.get(DataTable, table.id) is table
    assert table.live_transaction_id == transaction_b
    assert table.columns[-1]["name"] == "new_column_b"
