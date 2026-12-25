"""Empty direct storage must not expand graph identities or alter populated reads."""

import uuid
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest
from sqlalchemy.dialects import postgresql

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_timeseries_observations import EntityTimeSeriesObservation
from backend.modules.ontology.timeseries import direct_observations, observations
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_result_cache import (
    _has_direct_observations,
    summary_cache_context,
)

pytestmark = pytest.mark.integration


def seed(session, project, tenant_id):
    entity = Entity(
        project_id=project.id,
        tenant_id=tenant_id,
        entity_type="person",
        canonical_name="Measured person",
    )
    session.add(entity)
    session.flush()
    row = EntityTimeSeriesObservation(
        project_id=project.id,
        tenant_id=tenant_id,
        entity_id=entity.id,
        property_name="rating",
        observed_at=datetime(2025, 1, 1, tzinfo=timezone.utc),
        value=7,
        value_type="number",
        evidence="Recorded measurement",
        deduplication_key="fixture",
    )
    session.add(row)
    session.flush()
    return entity, row


def test_empty_tenant_skips_source_owner_expansion(db_session, project, monkeypatch):
    seed(db_session, project, uuid.uuid4())
    owners = Mock(side_effect=AssertionError("Empty storage must not expand identities"))
    monkeypatch.setattr(direct_observations, "source_owners", owners)
    assert (
        observations.list_direct_observations(
            db_session,
            entity_ids=[uuid.uuid4()],
            tenant_id=uuid.uuid4(),
            property_names=frozenset({"rating"}),
        )
        == []
    )
    owners.assert_not_called()


@pytest.mark.parametrize("matches", [True, False])
def test_populated_tenant_retains_identity_scope_and_property_filters(
    db_session, project, monkeypatch, matches
):
    tenant = project.tenant_id
    entity, row = seed(db_session, project, tenant)
    owners = Mock(wraps=observations.source_owners)
    monkeypatch.setattr(direct_observations, "source_owners", owners)
    result = observations.list_direct_observations(
        db_session,
        entity_ids=[entity.id],
        tenant_id=tenant,
        property_name="rating" if matches else "absent",
    )
    assert [value.id for value in result] == ([row.id] if matches else [])
    owners.assert_called_once()
    assert (
        observations.list_direct_observations(
            db_session, entity_ids=[uuid.uuid4()], tenant_id=tenant, property_name="rating"
        )
        == []
    )


def test_presence_probe_does_not_scan_property_or_time_filters(monkeypatch):
    tenant = uuid.uuid4()
    session = Mock()
    session.scalar.return_value = False
    owners = Mock(side_effect=AssertionError("Empty storage must not expand identities"))
    monkeypatch.setattr(direct_observations, "source_owners", owners)
    assert (
        observations.list_direct_observations(
            session,
            entity_ids=[uuid.uuid4()],
            tenant_id=tenant,
            property_name="absent",
            start=datetime(2200, 1, 1, tzinfo=timezone.utc),
        )
        == []
    )
    statement = session.scalar.call_args.args[0]
    sql = str(
        statement.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    )
    predicate = sql.split("WHERE", 1)[1]
    assert "tenant_id" in predicate and str(tenant) in predicate
    assert "property_name" not in predicate and "observed_at" not in predicate
    owners.assert_not_called()


def test_summary_presence_only_blocks_requested_properties(db_session, project):
    seed(db_session, project, project.tenant_id)
    options = {"tenant_id": project.tenant_id, "project_id": project.id}

    assert _has_direct_observations(db_session, **options, property_names=frozenset({"rating"}))
    assert not _has_direct_observations(db_session, **options, property_names=frozenset({"games"}))
    assert not _has_direct_observations(db_session, **options, property_names=frozenset())


def test_summary_context_rejects_only_relevant_direct_observations(
    db_session, project, monkeypatch
):
    from backend.modules.permissions.data_access import caller_dependence, shared_reads

    seed(db_session, project, project.tenant_id)
    monkeypatch.setattr(shared_reads, "unrestricted_project_access", lambda *_: True)
    # Isolate the requested-property check from the separately tested input proof.
    monkeypatch.setattr(caller_dependence, "summary_inputs_are_open", lambda *_: True)
    request = HistorySummaryRequest(
        start=datetime(2025, 1, 1, tzinfo=timezone.utc),
        end=datetime(2025, 12, 31, tzinfo=timezone.utc),
        anchor_property="games",
    )
    options = {
        "tenant_id": project.tenant_id,
        "project_id": project.id,
        "branch_id": None,
        "request": request,
        "serve_last_complete": True,
    }

    assert summary_cache_context(db_session, **options, property_names=frozenset({"games"}))
    assert (
        summary_cache_context(db_session, **options, property_names=frozenset({"rating"})) is None
    )
