"""Qualified replay serializes on independent PostgreSQL connections."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import monotonic, sleep

import pytest
from sqlalchemy import create_engine, text
from sqlmodel import Session

from backend.core.ontology.registry.core import create_entity
from backend.core.ontology.registry.relationships import create_relationship
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import start_projection_run
from backend.tests.integration.ontology.test_property_index_recovery_concurrency import (
    committed as committed,
)
from backend.tests.support import database_fixtures as databases
from backend.tests.support.acting_person import acting_as
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_template as reader_database_template,
)
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_url as reader_database_url,
)


@pytest.fixture
def governed_engine(reader_database_url):
    """Connections as the runtime role, where a person's writes are admitted."""
    options = {"options": databases._RUNTIME_OPTIONS}
    result = create_engine(reader_database_url.update_query_dict(options))
    try:
        yield result
    finally:
        result.dispose()


def test_qualified_replay_waits_for_uncommitted_fact(committed, governed_engine):
    setup, project, _ = committed
    engine = governed_engine
    author, tenant_id = project.owner_id, project.tenant_id
    _, envelope = start_projection_run(
        setup,
        project_id=project.id,
        tenant_id=project.tenant_id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=project.id,
        trigger_kind="contract_qualified_fact",
        projector_id="contract_qualified_fact",
        write_scope=f"contract:{project.id}:qualified-fact",
    )
    person = create_entity(setup, project.id, "person", "Person", projection_envelope=envelope)
    employer = create_entity(
        setup, project.id, "organization", "Employer", projection_envelope=envelope
    )
    ids = project.id, person.id, employer.id
    setup.commit()

    def write(session):
        return create_relationship(
            session,
            *ids,
            "reported_employment",
            properties={"reporting_year": 2024},
            projection_envelope=envelope,
            qualifier_discriminators=["reporting_year"],
        )

    ready = Event()
    pids = []

    def replay():
        with acting_as(author, tenant_id), Session(engine) as session:
            session.execute(text("SET LOCAL lock_timeout = '5s'"))
            pids.append(session.execute(text("SELECT pg_backend_pid()")).scalar_one())
            ready.set()
            result = write(session)
            identity = result.id
            session.commit()
            return identity

    with (
        acting_as(author, tenant_id),
        Session(engine) as owner,
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        first = write(owner)
        first_id = first.id
        owner_pid = owner.execute(text("SELECT pg_backend_pid()")).scalar_one()
        pending = pool.submit(replay)
        try:
            assert ready.wait(5)
            deadline = monotonic() + 3
            while monotonic() < deadline:
                blockers = owner.execute(
                    text("SELECT pg_blocking_pids(:pid)"), {"pid": pids[0]}
                ).scalar_one()
                if owner_pid in blockers:
                    break
                sleep(0.01)
            else:
                raise AssertionError("Replay did not wait for the qualified fact's transaction")
            owner.commit()
            assert pending.result(timeout=5) == first_id
        finally:
            owner.rollback()
