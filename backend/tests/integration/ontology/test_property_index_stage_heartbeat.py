"""Liveness coverage for detached property-index stage telemetry."""

from __future__ import annotations

import uuid
from typing import Any, cast

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.runtime import Claimed, claim_run
from backend.core.runtime.heartbeat import _beat_once
from backend.models.projects.projects import Project
from backend.models.tables.tabular_property_index import TabularOntologyPropertyIndexRun
from backend.modules.ontology.tabular_mapping.property_index_runs import (
    PROPERTY_INDEX_RUN_KIND,
    schedule_property_index_run,
)
from backend.tests.unit.tabular.test_tabular_property_index_runs import _graph_run
from backend.workers.tabular_property_index import _tag_property_index_session

pytestmark = pytest.mark.integration


def test_heartbeat_updates_child_and_active_stage_liveness(
    db_session: Session, session_factory, project: Project
) -> None:
    graph_run, _ = _graph_run(db_session, project, entity_count=1)
    run = schedule_property_index_run(db_session, materialization_run=graph_run)
    db_session.commit()
    claim = claim_run(db_session, PROPERTY_INDEX_RUN_KIND, run.id)
    assert isinstance(claim, Claimed)
    db_session.commit()

    owned, _deadline = _beat_once(
        PROPERTY_INDEX_RUN_KIND,
        run.id,
        claim.lease_token,  # type: ignore[arg-type]
        session_factory,
    )

    assert owned is True
    db_session.expire_all()
    refreshed = db_session.get(TabularOntologyPropertyIndexRun, run.id)
    assert refreshed is not None
    assert refreshed.heartbeat_at is not None
    assert refreshed.active_stage_heartbeat_at == refreshed.heartbeat_at


def test_transaction_local_application_tag_does_not_leak_from_connection_pool(
    db_session: Session,
) -> None:
    parent = uuid.uuid4()
    expected = f"pi:index:{parent.hex}"

    engine = db_session.get_bind().engine
    with engine.connect() as connection:
        transaction = connection.begin()
        _tag_property_index_session(cast(Any, connection), parent, "index-properties")
        assert connection.execute(text("SHOW application_name")).scalar_one() == expected
        transaction.commit()

        assert connection.execute(text("SHOW application_name")).scalar_one() != expected
