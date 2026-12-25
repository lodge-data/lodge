"""The shared-summary input probe does not confuse private documents with data."""

import json
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.worker_job_helpers import client as redis_client_fixture

pytestmark = pytest.mark.integration


@pytest.fixture
def redis_backend():
    yield from redis_client_fixture.__wrapped__()


def test_unrelated_document_does_not_open_protected_ontology_inputs(
    engine, owner_engine, access_fixture: AccessFixture
):
    fixture = access_fixture
    with Session(owner_engine) as session:
        requirement = intern_requirements(
            session,
            fixture.project,
            AccessRequirements(
                frozenset({ScopeRequirement(fixture.dimension, frozenset({fixture.first}))})
            ),
        )
        document = Document(
            project_id=fixture.project,
            tenant_id=fixture.tenant,
            title="Private document",
            source_path="private.txt",
        )
        entity = Entity(
            project_id=fixture.project,
            tenant_id=fixture.tenant,
            entity_type="Player",
            canonical_name="Open player",
        )
        session.add_all([document, entity])
        session.flush()
        session.execute(
            text("UPDATE documents SET own_access_tuple_id=:t WHERE id=:id"),
            {"t": requirement, "id": document.id},
        )
        entity_id, document_id = entity.id, document.id
        session.commit()

    def allowed(principal=fixture.principal, tenant=fixture.tenant):
        with tenant_scope(tenant), principal_scope(principal), Session(engine) as session:
            return session.execute(
                text("SELECT lodge_summary_inputs_open(:p)"), {"p": fixture.project}
            ).scalar_one()

    assert allowed() is True
    assert allowed(principal=AccessPrincipal("public_app", f"public-app:{uuid.uuid4()}")) is True
    assert allowed(principal=None) is False
    assert allowed(tenant=uuid.uuid4()) is False
    with (
        tenant_scope(fixture.tenant),
        principal_scope(fixture.principal),
        Session(engine) as session,
    ):
        assert (
            session.execute(
                text("SELECT id FROM documents WHERE id=:id"), {"id": document_id}
            ).first()
            is None
        )
    with Session(owner_engine) as session:
        session.execute(
            text(
                "INSERT INTO lodge_private.access_record_holds(project_id, target_kind, target_id) "
                "VALUES (:p, 'entity', :id)"
            ),
            {"p": fixture.project, "id": entity_id},
        )
        session.commit()
    assert allowed() is False
    with Session(owner_engine) as session:
        session.execute(
            text("DELETE FROM lodge_private.access_record_holds WHERE project_id=:p"),
            {"p": fixture.project},
        )
        session.commit()
    assert allowed() is True
    with Session(owner_engine) as session:
        session.execute(
            text("UPDATE entities SET own_access_tuple_id=:t WHERE id=:id"),
            {"t": requirement, "id": entity_id},
        )
        session.commit()
    assert allowed() is False


def test_time_series_cache_writes_advance_the_project_version(
    engine, owner_engine, access_fixture, monkeypatch
):
    from backend.models.base import utcnow
    from backend.models.tables.entity_timeseries_cache import EntityTimeSeriesCache
    from backend.modules.ontology.timeseries.cache_write import rebuild_cache_for_mapping
    from backend.modules.ontology.timeseries.summary_input_versions import (
        summary_input_triggers_installed,
    )
    from tests.integration.tabular.test_normalized_timeseries_cache import prepare

    project = SimpleNamespace(id=access_fixture.project, tenant_id=access_fixture.tenant)
    with Session(owner_engine) as session:
        _, _, _, mapping, ref = prepare(session, project, monkeypatch)
        assert summary_input_triggers_installed(session)
        rebuild_cache_for_mapping(
            session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
        )
        cache_id = ref.id
        session.commit()
    with Session(owner_engine) as session:
        version_sql = text(
            "SELECT coalesce(max(id), 0), count(*) FROM read_cache_changes WHERE project_id=:p"
        )
        before = session.execute(version_sql, {"p": project.id}).one()
        cache = session.get(EntityTimeSeriesCache, cache_id)
        cache.value_number = [42.0, 9.0, 7.0]
        session.add(cache)
        session.commit()
        after_owner = session.execute(version_sql, {"p": project.id}).one()
        assert after_owner != before
    with (
        tenant_scope(access_fixture.tenant),
        principal_scope(access_fixture.principal),
        Session(engine) as session,
    ):
        cache = session.get(EntityTimeSeriesCache, cache_id)
        cache.value_number = [13.0, 9.0, 7.0]
        session.add(cache)
        session.commit()
        assert session.execute(version_sql, {"p": project.id}).one() != after_owner


@pytest.mark.parametrize(
    "column",
    [
        {"name": "__lodge_access_sources", "type": "TEXT"},
        {"name": "__lodge_access_tuple", "type": "TEXT"},
        {"name": "points", "type": "DOUBLE", "access_markings": ["private"]},
        {"name": "points", "type": "DOUBLE", "access_markings": None},
        "invalid column definition",
    ],
)
def test_open_input_guard_rejects_row_and_column_access_metadata(
    engine, owner_engine, access_fixture, monkeypatch, column
):
    from tests.integration.tabular.test_normalized_timeseries_cache import prepare

    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        table, _, _, _, _ = prepare(session, project, monkeypatch)
        table_id = table.id

    def open_inputs():
        with (
            tenant_scope(fixture.tenant),
            principal_scope(fixture.principal),
            Session(engine) as session,
        ):
            return session.execute(
                text("SELECT lodge_summary_inputs_open(:p)"), {"p": fixture.project}
            ).scalar_one()

    assert open_inputs()
    with Session(owner_engine) as session:
        session.execute(
            text("UPDATE data_tables SET columns=CAST(:columns AS jsonb) WHERE id=:id"),
            {"columns": json.dumps([column]), "id": table_id},
        )
        session.commit()
    assert not open_inputs()


@pytest.mark.sacred
def test_public_reader_receives_worker_projection_with_unrelated_private_document(
    engine, owner_engine, access_fixture, monkeypatch, redis_backend
):
    from backend.api.ontology.entity_cohort import read_timeseries_summary_cohort
    from backend.models.base import utcnow
    from backend.modules.ontology.timeseries import summary_projection, summary_result_cache
    from backend.modules.ontology.timeseries.cache_write import rebuild_cache_for_mapping
    from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
    from backend.modules.ontology.timeseries.summary_descriptor import build_descriptor
    from backend.modules.ontology.timeseries.summary_projection_cache import summary_shape_id
    from backend.modules.permissions.disclosure import public_disclosure
    from tests.integration.tabular.test_normalized_timeseries_cache import prepare

    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        requirement = intern_requirements(
            session,
            fixture.project,
            AccessRequirements(
                frozenset({ScopeRequirement(fixture.dimension, frozenset({fixture.first}))})
            ),
        )
        doc = Document(
            project_id=fixture.project,
            tenant_id=fixture.tenant,
            title="Private document",
            source_path="private.txt",
        )
        session.add(doc)
        session.flush()
        session.execute(
            text("UPDATE documents SET own_access_tuple_id=:t WHERE id=:id"),
            {"t": requirement, "id": doc.id},
        )
        _, _, _, mapping, ref = prepare(session, project, monkeypatch)
        entity_id = ref.entity_id
        rebuild_cache_for_mapping(
            session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
        )
        session.commit()

    client = redis_backend
    monkeypatch.setattr(summary_projection, "_client", lambda: client)
    monkeypatch.setattr(summary_result_cache, "_client", lambda: client)
    monkeypatch.setattr(summary_projection, "queue_summary_shape_refresh", lambda *_: None)
    monkeypatch.setattr(summary_projection, "index_shape", lambda *a, **k: None)
    request = HistorySummaryRequest(
        start=datetime(2023, 1, 1, tzinfo=UTC),
        end=datetime(2023, 12, 31, tzinfo=UTC),
        anchor_property="score",
        windows=[
            {"key": "early", "start": "2023-01-01T00:00:00Z", "end": "2023-02-28T00:00:00Z"},
            {"key": "late", "start": "2023-03-01T00:00:00Z", "end": "2023-12-31T00:00:00Z"},
        ],
        projection={"measures": ["entity_count", "window_entity_count"]},
    )
    dimensions = {
        "cohort_entity_type": "person",
        "cohort_property_filters": [],
        "cohort_group_filters": {},
    }
    principal = AccessPrincipal(
        "public_app", f"public-app:{uuid.uuid4()}", viewer_project_id=fixture.project
    )
    for other_project in (None, uuid.uuid4()):
        unbound = AccessPrincipal(
            "public_app", principal.principal_id, viewer_project_id=other_project
        )
        with (
            tenant_scope(fixture.tenant),
            principal_scope(unbound),
            public_disclosure(),
            Session(engine) as session,
        ):
            assert summary_result_cache.summary_cache_context(
                session,
                tenant_id=fixture.tenant,
                project_id=fixture.project,
                branch_id=None,
                property_names=frozenset({"score"}),
                request=request,
                shape_dimensions=dimensions,
                allow_open_inputs=True,
            ) is None
    with (
        tenant_scope(fixture.tenant),
        principal_scope(principal),
        public_disclosure(),
        Session(engine) as session,
    ):
        context = summary_result_cache.summary_cache_context(
            session,
            tenant_id=fixture.tenant,
            project_id=fixture.project,
            branch_id=None,
            property_names=frozenset({"score"}),
            request=request,
            shape_dimensions=dimensions,
            allow_open_inputs=True,
        )
    assert context is not None and context.open_inputs
    descriptor = build_descriptor(
        shape_id=summary_shape_id(context.stable_prefix, None),
        stable_prefix=context.stable_prefix,
        tenant_id=fixture.tenant,
        project_id=fixture.project,
        branch_id=None,
        open_inputs=True,
        property_names=["score"],
        request=request,
        group_filters={},
        shape_dimensions=dimensions,
    )
    with Session(owner_engine) as session:
        assert summary_projection.refresh_summary_shape(
            session, descriptor, can_publish=lambda: True
        )
    # A public read must survive loss of the hot Redis copy.
    client.flushall()
    with (
        tenant_scope(fixture.tenant),
        principal_scope(principal),
        public_disclosure(),
        Session(engine) as session,
    ):
        result = read_timeseries_summary_cohort(
            session=session,
            project_id=fixture.project,
            tenant_id=fixture.tenant,
            recorder=lambda *a, **k: None,
            cohort=SimpleNamespace(
                limit=100, prop=[], group_filters={}, cursor=None, entity_type="person"
            ),
            summary=request,
            as_of=request.end,
            property_names=["score"],
            compute_gate=lambda: pytest.fail("a warm projection must not rescan sources"),
        )
    assert result["summary_projection"]["fresh"] is True
    assert result["summary_index"]["measures"]["entity_count"] == 1
    assert [
        (window["key"], window["entity_count"]) for window in result["summary_index"]["windows"]
    ] == [
        ("early", 1),
        ("late", 1),
    ]

    detail_request = request.model_copy(update={"projection": None})
    with (
        tenant_scope(fixture.tenant),
        principal_scope(principal),
        public_disclosure(),
        Session(engine) as session,
    ):
        detail_context = summary_result_cache.summary_cache_context(
            session,
            tenant_id=fixture.tenant,
            project_id=fixture.project,
            branch_id=None,
            property_names=frozenset({"score"}),
            request=detail_request,
            shape_dimensions=dimensions,
            allow_open_inputs=True,
        )
    assert detail_context is not None and detail_context.open_inputs
    detail_descriptor = build_descriptor(
        shape_id=summary_shape_id(detail_context.stable_prefix, None),
        stable_prefix=detail_context.stable_prefix,
        tenant_id=fixture.tenant,
        project_id=fixture.project,
        branch_id=None,
        open_inputs=True,
        property_names=["score"],
        request=detail_request,
        group_filters={},
        shape_dimensions=dimensions,
    )
    with Session(owner_engine) as session:
        assert summary_projection.refresh_summary_shape(
            session, detail_descriptor, can_publish=lambda: True
        )
    client.flushall()
    with (
        tenant_scope(fixture.tenant),
        principal_scope(principal),
        public_disclosure(),
        Session(engine) as session,
    ):
        detail = read_timeseries_summary_cohort(
            session=session,
            project_id=fixture.project,
            tenant_id=fixture.tenant,
            recorder=lambda *a, **k: None,
            cohort=SimpleNamespace(
                limit=100,
                prop=[],
                group_filters={},
                cursor=None,
                entity_type="person",
                view="summary",
                fields=[],
            ),
            summary=detail_request,
            as_of=detail_request.end,
            property_names=["score"],
            compute_gate=lambda: pytest.fail("a warm detail summary must not rescan sources"),
        )
    assert detail["summary_projection"]["fresh"] is True
    assert len(detail["items"]) == 1

    racing_request = detail_request.model_copy(update={"value_fields": ["count"]})
    with (
        tenant_scope(fixture.tenant),
        principal_scope(principal),
        public_disclosure(),
        Session(engine) as session,
    ):
        racing_context = summary_result_cache.summary_cache_context(
            session,
            tenant_id=fixture.tenant,
            project_id=fixture.project,
            branch_id=None,
            property_names=frozenset({"score"}),
            request=racing_request,
            shape_dimensions=dimensions,
            allow_open_inputs=True,
        )
    assert racing_context is not None
    racing_descriptor = build_descriptor(
        shape_id=summary_shape_id(racing_context.stable_prefix, None),
        stable_prefix=racing_context.stable_prefix,
        tenant_id=fixture.tenant,
        project_id=fixture.project,
        branch_id=None,
        open_inputs=True,
        property_names=["score"],
        request=racing_request,
        group_filters={},
        shape_dimensions=dimensions,
    )
    summarize = summary_projection.summarize_cached_cohort

    def restrict_during_build(*args, **kwargs):
        built = summarize(*args, **kwargs)
        with Session(owner_engine) as session:
            session.execute(
                text("UPDATE entities SET own_access_tuple_id=:t WHERE id=:id"),
                {"t": requirement, "id": entity_id},
            )
            session.commit()
        return built

    monkeypatch.setattr(summary_projection, "summarize_cached_cohort", restrict_during_build)
    with Session(owner_engine) as session:
        assert not summary_projection.refresh_summary_shape(session, racing_descriptor)
    assert summary_result_cache.read_cached_cohort_projection(racing_context) is None
    with (
        tenant_scope(fixture.tenant),
        principal_scope(principal),
        public_disclosure(),
        Session(engine) as session,
    ):
        restricted = read_timeseries_summary_cohort(
            session=session,
            project_id=fixture.project,
            tenant_id=fixture.tenant,
            recorder=lambda *a, **k: None,
            cohort=SimpleNamespace(
                limit=100, prop=[], group_filters={}, cursor=None, entity_type="person"
            ),
            summary=request,
            as_of=request.end,
            property_names=["score"],
            compute_gate=lambda: pytest.fail("restricted sources must not be scanned"),
        )
    assert restricted["items"] == []
    assert restricted["summary_index"]["measures"]["entity_count"] == 0
