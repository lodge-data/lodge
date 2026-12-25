"""Independent transactions minting contract versions for one entity type.

Production dispatched 49 tabular materialization runs for mappings that all
target ``market_instrument``. Every run re-syncs that type's source-defined
resolution contract, each read the same ``max(version)``, and all but one died
on ``uq_entity_resolution_contract_version`` -- losing an entire run to a
contract sync that had nothing to reconcile.
"""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from threading import Barrier, Event
from time import monotonic, sleep

import pytest
from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.identity_resolution.common import (
    lock_resolution_contract_lineage,
)
from backend.modules.ontology.identity_resolution.contract_admin import (
    active_contract_for_type,
    supersede_contract,
)
from backend.modules.ontology.identity_resolution.source_contracts.source_contract_store import (
    ensure_source_defined_resolution_contract_for_mapping,
)
from backend.tests.integration.tabular.test_materialization_preparation_progress_lock import (
    committed_project as committed_project,
)

pytestmark = pytest.mark.integration

ENTITY_TYPE = "market_instrument"
CONCURRENCY = 4


def _mapping(project_id: uuid.UUID, index: int) -> tuple[DataTable, TabularOntologyMapping]:
    table = DataTable(
        project_id=project_id,
        display_name=f"instrument series {index}",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "instrument_id", "type": "TEXT"}],
        row_count=0,
        source_filename=f"instruments_{index}.csv",
    )
    mapping = TabularOntologyMapping(
        project_id=project_id,
        datatable_id=table.id,
        version=1,
        status="active",
        name=f"instrument series {index} mapping",
        schema_fingerprint="instrument-schema",
        mapping_config={
            "entity_type": ENTITY_TYPE,
            "identity_columns": ["instrument_id"],
            "name_column": None,
            "property_mappings": [],
            "relationship_mappings": [],
            "aggregation": "row_per_entity",
            "identity_resolution": {
                "identifier_claims": [
                    {
                        "namespace": "instrument_id",
                        "column": "instrument_id",
                        "role": "entity_unique",
                    }
                ]
            },
        },
    )
    return table, mapping


def _contracts(engine, project_id: uuid.UUID) -> list[EntityResolutionContract]:
    with Session(engine) as session:
        return list(
            session.exec(
                select(EntityResolutionContract)
                .where(col(EntityResolutionContract.project_id) == project_id)
                .where(col(EntityResolutionContract.entity_type_name) == ENTITY_TYPE)
                .order_by(col(EntityResolutionContract.version).asc())
            )
        )


def _run_together(work, count: int) -> list:
    barrier = Barrier(count)
    with ThreadPoolExecutor(max_workers=count) as pool:
        # Each writer works as the person the fixture signs in, as a worker does.
        futures = [pool.submit(copy_context().run, work, barrier, index) for index in range(count)]
        return [future.result(timeout=60) for future in futures]


def test_concurrent_supersedes_number_versions_without_colliding(engine, committed_project):
    """Every writer commits; nobody reuses a version another writer consumed."""

    project_id = committed_project[1].id

    def author(barrier: Barrier, index: int) -> int:
        with Session(engine) as session:
            session.execute(text("SET LOCAL lock_timeout = '30s'"))
            barrier.wait(timeout=30)
            current = active_contract_for_type(
                session,
                tenant_id=None,
                project_id=project_id,
                entity_type_name=ENTITY_TYPE,
            )
            row = supersede_contract(
                session,
                tenant_id=None,
                project_id=project_id,
                entity_type_name=ENTITY_TYPE,
                current=current,
                metadata_json={"authored_by_thread": index},
            )
            version = row.version
            session.commit()
            return version

    versions = _run_together(author, CONCURRENCY)
    assert sorted(versions) == list(range(1, CONCURRENCY + 1))
    rows = _contracts(engine, project_id)
    assert [row.version for row in rows] == list(range(1, CONCURRENCY + 1))
    # Supersede semantics survive the race: exactly one version stays in force.
    assert sum(row.enabled for row in rows) == 1


def test_concurrent_source_syncs_reuse_the_committed_contract(engine, committed_project):
    """A burst of materialization completions mints one version, not one each."""

    project_id = committed_project[1].id
    with Session(engine) as session:
        mapping_ids = []
        for index in range(CONCURRENCY):
            table, mapping = _mapping(project_id, index)
            session.add_all([table, mapping])
            mapping_ids.append(mapping.id)
        session.commit()

    def sync(barrier: Barrier, index: int) -> uuid.UUID:
        with Session(engine) as session:
            session.execute(text("SET LOCAL lock_timeout = '30s'"))
            mapping = session.get(TabularOntologyMapping, mapping_ids[index])
            barrier.wait(timeout=30)
            contract = ensure_source_defined_resolution_contract_for_mapping(
                session,
                mapping=mapping,
                tenant_id=None,
                actor_id=None,
            )
            assert contract is not None
            contract_id = contract.id
            session.commit()
            return contract_id

    contract_ids = _run_together(sync, CONCURRENCY)
    rows = _contracts(engine, project_id)
    assert [row.version for row in rows] == [1]
    # The losers waited, re-read, and matched the winner's row rather than
    # stacking a redundant version apiece.
    assert set(contract_ids) == {rows[0].id}
    assert rows[0].enabled is True


def test_waiter_outlives_the_run_kind_lock_timeout(engine, committed_project):
    """A materialization caps lock waits at 10s; the lineage wait must survive it.

    Blocking on ``pg_advisory_xact_lock`` would abort the waiting transaction at
    that ceiling, trading the unique violation for a lock timeout that fails the
    whole materialization run.
    """

    project_id = committed_project[1].id
    held = Event()
    hold_seconds = 3.0

    def hold() -> None:
        with Session(engine) as holder:
            lock_resolution_contract_lineage(
                holder,
                tenant_id=None,
                project_id=project_id,
                entity_type_name=ENTITY_TYPE,
            )
            held.set()
            sleep(hold_seconds)
            holder.rollback()

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(copy_context().run, hold)
        assert held.wait(timeout=10)
        with Session(engine) as waiter:
            # Tighter than any run kind's ceiling, and far shorter than the hold.
            waiter.execute(text("SET LOCAL lock_timeout = '250ms'"))
            started = monotonic()
            lock_resolution_contract_lineage(
                waiter,
                tenant_id=None,
                project_id=project_id,
                entity_type_name=ENTITY_TYPE,
            )
            waited = monotonic() - started
            waiter.rollback()
        future.result(timeout=30)
    # It waited out the holder rather than aborting at its own lock_timeout.
    assert waited >= hold_seconds - 1
