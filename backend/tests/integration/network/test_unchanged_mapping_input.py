"""A mapping whose rows did not change keeps its last load instead of reloading.

Production: a pipeline rewrote one table every 15 minutes and its transform
stamped every row with the time it ran, so the table changed each time and
all ten mappings on it reloaded, one after another, about five minutes in
all. Their rows had not changed since the sheets were last edited.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlmodel import select

from backend.api.tabular_ontology.mappings import _materialization_run_read
from backend.config import settings
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.tabular_ontology_schemas import UNCHANGED_INPUT_OF_OPTION
from backend.modules.ontology import tabular_mapping
from backend.modules.ontology.projection import materialization_dependencies
from backend.modules.ontology.projection.materialization_dependencies import (
    relationship_dependency_fingerprint,
)
from backend.modules.ontology.tabular_mapping.materialization import input_plan
from backend.modules.ontology.tabular_mapping.materialization.provenance import _fail_run
from backend.tests.integration.tabular.materialization_lifecycle_support import _run
from backend.tests.integration.tabular.test_tabular_materialization_provenance_modes import (
    _columns,
    _mapping,
    _seed_entity_type,
)
from backend.tests.integration.operations.test_transaction_changes import ledger  # noqa: F401
from backend.tests.support.row_stream_helpers import fake_arrow_open_row_stream_by_table

pytestmark = pytest.mark.integration

_KEPT = UNCHANGED_INPUT_OF_OPTION


def _row(key, *, region="NA", tier="1", observed_at="2026-11-20T03:11:42Z"):
    return {
        "account_id": f"https://openalex.org/W{key}",
        "account_name": f"Account {key}",
        "region": region,
        "tier": tier,
        "observed_at": observed_at,
    }


@pytest.fixture
def source(db_session, project, monkeypatch, ledger):  # noqa: F811
    """One table, rows served by the full read, and a way to publish a snapshot."""

    table, commit, _blobs, _opened = ledger
    table.columns = _columns("account_id", "account_name", "region", "tier", "observed_at")
    table.pk_columns = ["account_id"]
    db_session.add(table)
    _seed_entity_type(db_session, project, "account")
    rows_by_table = {table.id: []}
    stream = fake_arrow_open_row_stream_by_table(rows_by_table)
    monkeypatch.setattr(tabular_mapping, "open_row_stream", stream)
    monkeypatch.setattr(input_plan, "open_row_stream", stream)

    def publish(rows):
        rows_by_table[table.id] = list(rows)
        transaction, _file = commit("snapshot", rows_by_table[table.id])
        table.row_count = len(rows)
        db_session.add(table)
        db_session.commit()
        return transaction

    return table, publish


def _filtered_mapping(db_session, table, region):
    """A row-provenance mapping that reads only ``region``'s rows.

    Several mappings on one table each need their own version number.
    """

    existing = db_session.exec(
        select(TabularOntologyMapping).where(TabularOntologyMapping.datatable_id == table.id)
    ).all()
    if not existing:
        mapping = _mapping(db_session, table, property_provenance_mode="row")
    else:
        template = existing[0]
        mapping = TabularOntologyMapping(
            tenant_id=template.tenant_id,
            project_id=template.project_id,
            datatable_id=template.datatable_id,
            version=max(int(row.version) for row in existing) + 1,
            status="active",
            name=f"{template.name} {region}",
            schema_fingerprint=template.schema_fingerprint,
            mapping_config=dict(template.mapping_config),
        )
    mapping.mapping_config = {**mapping.mapping_config, "row_filter": {"region": region}}
    db_session.add(mapping)
    db_session.commit()
    db_session.refresh(mapping)
    return mapping


def _depends_on(monkeypatch, dependent, target):
    """Make ``dependent``'s relationships resolve against ``target``."""

    monkeypatch.setattr(
        materialization_dependencies,
        "resolved_mapping_dependency_ids",
        lambda _session, *, mapping, project_branch_id: (
            {target.id} if mapping.id == dependent.id else set()
        ),
    )


def _contributions(db_session, mapping):
    return sorted(
        db_session.execute(
            text(
                "SELECT id::text, source_transaction_id::text, updated_at::text, "
                "materialization_run_id::text FROM entity_tabular_contributions "
                "WHERE mapping_id=:mapping"
            ),
            {"mapping": mapping.id},
        ).tuples()
    )


def test_identical_rows_in_a_new_snapshot_keep_the_last_load(db_session, project, source):
    table, publish = source
    mapping = _filtered_mapping(db_session, table, "NA")
    first_transaction = publish([_row(1), _row(2)])
    first = _run(db_session, mapping, table, project, pipeline_context=True)
    before = _contributions(db_session, mapping)
    assert first.execution_options["input_digest"]
    assert _KEPT not in first.execution_options

    second_transaction = publish([_row(1), _row(2)])
    second = _run(db_session, mapping, table, project, pipeline_context=True)

    assert second.status == "completed"
    assert second.source_transaction_id == second_transaction.id
    assert second.execution_options[_KEPT] == {
        "run_id": str(first.id),
        "source_transaction_id": str(first_transaction.id),
    }
    assert second.execution_options["input_digest"] == first.execution_options["input_digest"]
    assert (second.row_count, second.entity_count) == (first.row_count, first.entity_count)
    # Nothing was written: every contribution still names the first load.
    assert _contributions(db_session, mapping) == before
    assert _materialization_run_read(second).unchanged_input_of_run_id == first.id
    assert _materialization_run_read(first).unchanged_input_of_run_id is None
    # The digest stays on the server: a reader could test guesses against it.
    assert "input_digest" not in _materialization_run_read(second).execution_options
    assert second.execution_options["input_digest"]


def test_a_later_unchanged_run_names_the_load_that_wrote_the_results(db_session, project, source):
    table, publish = source
    mapping = _filtered_mapping(db_session, table, "NA")
    publish([_row(1)])
    first = _run(db_session, mapping, table, project, pipeline_context=True)
    publish([_row(1)])
    _run(db_session, mapping, table, project, pipeline_context=True)
    publish([_row(1)])
    third = _run(db_session, mapping, table, project, pipeline_context=True)

    assert third.execution_options[_KEPT]["run_id"] == str(first.id)


def test_only_the_mapping_whose_rows_changed_reloads(db_session, project, source):
    table, publish = source
    north = _filtered_mapping(db_session, table, "NA")
    europe = _filtered_mapping(db_session, table, "EU")
    publish([_row(1), _row(2, region="EU")])
    _run(db_session, north, table, project, pipeline_context=True)
    _run(db_session, europe, table, project, pipeline_context=True)

    # A column only Europe's rows carry a value in changes; North's rows do not.
    publish([_row(1), _row(2, region="EU", tier="2")])
    north_again = _run(db_session, north, table, project, pipeline_context=True)
    europe_again = _run(db_session, europe, table, project, pipeline_context=True)

    assert _KEPT in north_again.execution_options
    assert _KEPT not in europe_again.execution_options
    assert "input_delta" in europe_again.execution_options


@pytest.mark.parametrize(
    "change",
    [
        pytest.param({"tier": "2"}, id="a-mapped-value"),
        pytest.param({"observed_at": "2026-11-20T03:26:42Z"}, id="an-unmapped-column"),
    ],
)
def test_any_change_in_the_rows_a_mapping_reads_reloads(db_session, project, source, change):
    # The digest covers every column the read returns, mapped or not: a
    # column the mapping does not name today may still feed its relationships,
    # names or claims, and proving which columns matter is not worth a stale graph.
    table, publish = source
    mapping = _filtered_mapping(db_session, table, "NA")
    publish([_row(1)])
    _run(db_session, mapping, table, project, pipeline_context=True)
    publish([_row(1, **change)])

    rerun = _run(db_session, mapping, table, project, pipeline_context=True)

    assert _KEPT not in rerun.execution_options


def test_row_order_counts(db_session, project, source):
    table, publish = source
    mapping = _filtered_mapping(db_session, table, "NA")
    publish([_row(1), _row(2)])
    _run(db_session, mapping, table, project, pipeline_context=True)
    publish([_row(2), _row(1)])

    rerun = _run(db_session, mapping, table, project, pipeline_context=True)

    assert _KEPT not in rerun.execution_options


def test_a_persons_request_always_loads(db_session, project, source):
    table, publish = source
    mapping = _filtered_mapping(db_session, table, "NA")
    publish([_row(1)])
    _run(db_session, mapping, table, project, pipeline_context=True)
    publish([_row(1)])

    manual = _run(db_session, mapping, table, project)

    assert _KEPT not in manual.execution_options
    assert manual.execution_options["input_digest"]


def test_a_rebuild_always_loads(db_session, project, source):
    table, publish = source
    mapping = _filtered_mapping(db_session, table, "NA")
    publish([_row(1)])
    _run(db_session, mapping, table, project, pipeline_context=True)
    publish([_row(1)])

    rebuilt = _run(db_session, mapping, table, project, pipeline_context=True, force=True)

    assert _KEPT not in rebuilt.execution_options


def test_a_changed_mapping_loads(db_session, project, source):
    table, publish = source
    mapping = _filtered_mapping(db_session, table, "NA")
    publish([_row(1)])
    _run(db_session, mapping, table, project, pipeline_context=True)
    mapping.mapping_config = {**mapping.mapping_config, "display_name": "Customer account"}
    db_session.add(mapping)
    db_session.commit()
    publish([_row(1)])

    rerun = _run(db_session, mapping, table, project, pipeline_context=True)

    assert _KEPT not in rerun.execution_options


def test_a_failed_attempt_since_the_last_load_forces_a_load(db_session, project, source):
    # A failed attempt may have committed part of its writes; only a full
    # load repairs them.
    table, publish = source
    mapping = _filtered_mapping(db_session, table, "NA")
    publish([_row(1)])
    _run(db_session, mapping, table, project, pipeline_context=True)
    failed = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        mapping_id=mapping.id,
        datatable_id=table.id,
        schema_fingerprint=mapping.schema_fingerprint,
        source_transaction_id=table.live_transaction_id,
        execution_options={"trigger_kind": "pipeline"},
        status="running",
    )
    db_session.add(failed)
    db_session.flush()
    _fail_run(db_session, failed, "worker lost")
    db_session.commit()
    publish([_row(1)])

    rerun = _run(db_session, mapping, table, project, pipeline_context=True)

    assert _KEPT not in rerun.execution_options


def test_a_run_over_the_size_limit_loads_without_comparing(
    db_session, project, source, monkeypatch
):
    table, publish = source
    mapping = _filtered_mapping(db_session, table, "NA")
    monkeypatch.setattr(settings, "materialization_unchanged_input_max_rows", 1)
    publish([_row(1), _row(2)])
    first = _run(db_session, mapping, table, project, pipeline_context=True)
    publish([_row(1), _row(2)])
    second = _run(db_session, mapping, table, project, pipeline_context=True)

    assert "input_digest" not in first.execution_options
    assert _KEPT not in second.execution_options


def test_dependents_see_a_kept_load_as_the_load_it_kept(db_session, project, source, monkeypatch):
    # A relationship resolves against its target mapping's entities. A kept
    # load wrote none, so a dependent's view of its targets is unchanged and
    # the dependent may keep its own load too.
    table, publish = source
    target = _filtered_mapping(db_session, table, "NA")
    dependent = _filtered_mapping(db_session, table, "EU")
    _depends_on(monkeypatch, dependent, target)
    publish([_row(1)])
    loaded = _run(db_session, target, table, project, pipeline_context=True)
    before = relationship_dependency_fingerprint(db_session, mapping=dependent)
    publish([_row(1)])
    kept = _run(db_session, target, table, project, pipeline_context=True)
    after = relationship_dependency_fingerprint(db_session, mapping=dependent)

    assert _KEPT in kept.execution_options
    assert before == after
    assert after[0]["latest_run_id"] == str(loaded.id)
    assert after[0]["latest_run_status"] == "completed"


def test_a_dependent_reloads_when_its_target_mapping_loaded(
    db_session, project, source, monkeypatch
):
    table, publish = source
    target = _filtered_mapping(db_session, table, "NA")
    dependent = _filtered_mapping(db_session, table, "EU")
    _depends_on(monkeypatch, dependent, target)
    publish([_row(1), _row(2, region="EU")])
    _run(db_session, target, table, project, pipeline_context=True)
    _run(db_session, dependent, table, project, pipeline_context=True)
    # The target's rows change, the dependent's do not: the dependent's
    # relationships may now resolve to different entities.
    publish([_row(1, tier="2"), _row(2, region="EU")])
    reloaded_target = _run(db_session, target, table, project, pipeline_context=True)
    dependent_again = _run(db_session, dependent, table, project, pipeline_context=True)

    assert _KEPT not in reloaded_target.execution_options
    assert _KEPT not in dependent_again.execution_options
