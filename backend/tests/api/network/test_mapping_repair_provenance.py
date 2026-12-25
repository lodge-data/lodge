"""Completed output repairs retain the original, certified observation drilldown."""

from copy import deepcopy
from datetime import datetime

import pyarrow as pa
import pytest
from sqlmodel import select

from backend.core.tables.duckdb import single
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.models.tables.tabular_timeseries_sources import (
    EntityTimeSeriesPropertyDefinition,
    EntityTimeSeriesSourceRefCoverage,
)
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.ontology.tabular_mapping.summary_repair import preview_summaries
from tests.api.tabular.test_tabular_virtual_property_provenance import get
from tests.integration.ontology.test_entity_profile_native_idempotency import (
    _install_native_profile_migration_helpers,  # noqa: F401
)
from tests.integration.network.test_mapping_output_repair import execute
from tests.integration.network.test_mapping_summary_repair import prepare, queue

pytestmark = pytest.mark.api


def test_repaired_summary_evidence_and_timeline_survive_repeated_repairs_and_undo(
    db_session, project, admin_client, monkeypatch
):
    table, _, mapping, entity, _ = prepare(db_session, project, monkeypatch)
    transaction = db_session.get(DataTableTransaction, table.live_transaction_id)
    transaction.schema_snapshot = table.columns
    db_session.add(transaction)
    db_session.commit()
    queries = []

    def files(session, datatable, transaction_id, *, columns=None):
        queries.append(transaction_id)
        yield pa.table(
            {
                "playerid": [1, 1, 1],
                "points": [9.0, 3.0, 7.0],
                "played_at": [datetime(2023, 3, 1), datetime(2023, 1, 1), None],
            }
        )

    monkeypatch.setattr(single, "_active_arrow_tables", files)
    coverage = db_session.exec(
        select(EntityTimeSeriesSourceRefCoverage).where(
            EntityTimeSeriesSourceRefCoverage.mapping_id == mapping.id
        )
    ).one()
    publication = coverage.materialization_run_id
    runs = []
    for reduction, undo_index in (("sum", None), ("max", None), ("sum", 1), ("mean", None)):
        if undo_index is None:
            choices = {"score": reduction}
            _, token = preview_summaries(
                db_session, mapping=mapping, table=table, summaries=choices
            )
            run = queue(db_session, table, mapping, summaries=choices, token=token)
        else:
            run = queue(db_session, table, mapping, undo_run_id=runs[undo_index].id)
        execute(db_session, table, mapping, run)
        runs.append(run)
        response = get(admin_client, entity, "score")
        assert response.status_code == 200, response.text
        record = response.json()["records"][0]
        assert record["derivation"]["reduction"] == reduction
        assert record["accepted_run_id"] == str(run.id)
        assert record["materialization_run_id"] == str(publication)
        params = {
            key: record["timeline"][key]
            for key in ("source_ref_id", "materialization_run_id", "transaction_id")
        }
        params.update(start="2023-01-01T00:00:00", end="2023-04-01T00:00:00")
        response = admin_client.get(
            f"/api/ontology/entities/{entity.id}/timeseries/score", params=params
        )
        assert response.status_code == 200, response.text
        assert response.json()["point_count"] == 2
        assert response.json()["points"]
    assert queries == [transaction.id] * 4


@pytest.mark.parametrize("change", ["definition", "input", "plan", "publication"])
def test_repair_does_not_bypass_observation_certification(
    db_session, project, admin_client, monkeypatch, change
):
    table, _, mapping, entity, _ = prepare(db_session, project, monkeypatch)
    run = queue(db_session, table, mapping)
    execute(db_session, table, mapping, run)
    if change == "definition":
        definition = db_session.exec(
            select(EntityTimeSeriesPropertyDefinition).where(
                EntityTimeSeriesPropertyDefinition.mapping_id == mapping.id
            )
        ).one()
        definition.shadow = "latest"
        db_session.add(definition)
    elif change == "input":
        config = deepcopy(mapping.mapping_config)
        config["time_series_properties"][0]["value_column"] = "other_stat"
        mapping.mapping_config = config
        options = deepcopy(run.execution_options)
        options["output_repair"]["after_config"] = config
        run.execution_options = options
        db_session.add_all([mapping, run])
    elif change == "publication":
        coverage = db_session.exec(
            select(EntityTimeSeriesSourceRefCoverage).where(
                EntityTimeSeriesSourceRefCoverage.mapping_id == mapping.id
            )
        ).one()
        publication = db_session.get(
            TabularOntologyMaterializationRun, coverage.materialization_run_id
        )
        publication.source_transaction_id = None
        db_session.add(publication)
    else:
        options = deepcopy(run.execution_options)
        options["output_repair"]["source_transaction_id"] = "different"
        run.execution_options = options
        db_session.add(run)
    db_session.commit()
    response = get(admin_client, entity, "score")
    assert response.status_code == 422, response.text
