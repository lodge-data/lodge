"""Selective source discovery preserves complete, access-controlled results."""

import uuid
from collections.abc import Iterator
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import event, text
from sqlmodel import Session, select

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.base import utcnow
from backend.models.projects.projects import Project
from backend.models.tables.entity_timeseries_cache import EntityTimeSeriesCache
from backend.modules.ontology.timeseries import cohort
from backend.modules.ontology.timeseries.cache_write import rebuild_cache_for_mapping
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.integration.tabular.test_normalized_timeseries_cache import prepare
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration


@pytest.fixture(params=["unnamed viewer", "project owner"], autouse=True)
def reader(request: pytest.FixtureRequest, db_session: Session, project: Project) -> Iterator[None]:
    """Run under the fixture's guest, then as a person who reads the project by ownership.

    The second run evaluates the project-read policy through the readable-projects
    InitPlan instead of its guest branch, with the same plan audit on every statement.
    """
    if request.param == "unnamed viewer":
        yield
        return
    with principal_scope(AccessPrincipal("user", str(project.owner_id))):
        yield


def _prepare(session, project, monkeypatch):
    _, source, _, mapping, _ = prepare(session, project, monkeypatch)
    rebuild_cache_for_mapping(
        session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    cache = session.exec(
        select(EntityTimeSeriesCache).where(EntityTimeSeriesCache.source_ref_id == source.id)
    ).one()
    cache.value_string = ["selected", None, "selected"]
    session.add(cache)
    session.commit()
    return source.id, source.entity_id


def _discover(session, project, values, *, after=None):
    return cohort.discover_cached_cohort_sources(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        request=HistorySummaryRequest(
            start=datetime(2023, 1, 1, tzinfo=timezone.utc),
            end=datetime(2023, 3, 31, tzinfo=timezone.utc),
            anchor_property="score",
            group_by=["score"],
        ),
        property_names=["score"],
        group_filters={"score": values},
        source_id_after=after,
        source_limit=1,
    )


def test_selective_discovery_is_complete_with_fallback_and_keyset_paging(
    db_session, project, monkeypatch
):
    source_id, _ = _prepare(db_session, project, monkeypatch)
    reference = _discover(db_session, project, ["selected", *[f"other-{i}" for i in range(8)]])
    assert [row.source_ref_id for row in reference] == [source_id]
    statements = []

    def capture(_connection, _cursor, statement, _parameters, _context, _executemany):
        if "prefilter AS MATERIALIZED" in statement:
            statements.append(statement.split("), candidate_ids AS MATERIALIZED", 1)[0])

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", capture)
    try:
        assert _discover(db_session, project, ["selected"]) == reference
        assert _discover(db_session, project, ["other", "selected"]) == reference
    finally:
        event.remove(bind, "before_cursor_execute", capture)
    assert len(statements) == 2
    for statement, branch_count in zip(statements, (1, 2), strict=True):
        assert statement.count("allowed.project_id = %(project_id)s") == branch_count
        assert (
            statement.count("allowed.tenant_id IS NOT DISTINCT FROM CAST(%(tenant_id)s AS uuid)")
            == branch_count
        )
    assert _discover(db_session, project, ["selected", "selected"]) == reference
    assert (
        _discover(db_session, project, ["selected", *[f"other-{i}" for i in range(7)]]) == reference
    )
    assert _discover(db_session, project, ["missing"]) == []
    assert _discover(db_session, project, ["missing", "other"]) == []
    assert _discover(db_session, project, ["selected"], after=source_id) == []

    # Force a match above the bound to exercise the complete fallback without
    # manufacturing hundreds of unrelated source records.
    monkeypatch.setattr(cohort, "MAX_SELECTIVE_CANDIDATES", 0)
    fallbacks = []

    def capture_fallback(_connection, _cursor, statement, _parameters, _context, _executemany):
        if "FROM entity_timeseries_cache anchor" in statement:
            fallbacks.append(statement)

    event.listen(bind, "before_cursor_execute", capture_fallback)
    try:
        assert _discover(db_session, project, ["selected"]) == reference
        assert _discover(db_session, project, ["other", "selected"]) == reference
        assert _discover(db_session, project, ["missing"]) == []
    finally:
        event.remove(bind, "before_cursor_execute", capture_fallback)
    assert len(fallbacks) == 2


def test_selective_discovery_keeps_field_restrictions(
    engine, owner_engine, access_fixture, monkeypatch
):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        source_id, entity_id = _prepare(session, project, monkeypatch)
        requirement = intern_requirements(
            session,
            project.id,
            AccessRequirements(
                frozenset({ScopeRequirement(fixture.dimension, frozenset({fixture.first}))})
            ),
        )
        session.commit()

    def discover(values):
        with (
            tenant_scope(fixture.tenant),
            principal_scope(fixture.principal),
            Session(engine) as session,
        ):
            return _discover(session, project, values)

    assert [row.source_ref_id for row in discover(["selected"])] == [source_id]
    with Session(owner_engine) as session:
        session.execute(
            text(
                "INSERT INTO lodge_private.property_rule_contributions "
                "(project_id,target_kind,target_id,property_name,rule_id,tuple_id) "
                "VALUES (:project,'entity',:entity,'score',:rule,:requirement)"
            ),
            {
                "project": project.id,
                "entity": entity_id,
                "rule": uuid.uuid4(),
                "requirement": requirement,
            },
        )
        session.commit()
    for values in (["selected"], ["selected", "other"]):
        with pytest.raises(ValueError, match="complete normalized time-series coverage"):
            discover(values)
    # Exercise the discovery query's RLS independently of the coverage guard.
    monkeypatch.setattr(cohort, "_assert_complete_normalized_coverage", lambda *a, **kw: None)
    assert discover(["selected"]) == []
    assert discover(["selected", "other"]) == []
    assert discover(["selected", *[f"other-{i}" for i in range(8)]]) == []
    monkeypatch.setattr(cohort, "MAX_SELECTIVE_CANDIDATES", 0)
    assert discover(["selected"]) == []


def _add_position_cache(session, source_id):
    original = session.exec(
        select(EntityTimeSeriesCache).where(EntityTimeSeriesCache.source_ref_id == source_id)
    ).one()
    second = EntityTimeSeriesCache.model_validate(
        {
            **original.model_dump(),
            "id": uuid.uuid4(),
            "property_name": "position",
            "value_type": "string",
            "observed_at": [value for value in original.observed_at if value is not None][:1],
            "value_number": None,
            "value_string": ["guard"],
        }
    )
    session.add(second)
    session.commit()


def _discover_with_position(session, project, position):
    return cohort.discover_cached_cohort_sources(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        request=HistorySummaryRequest(
            start=datetime(2023, 1, 1, tzinfo=timezone.utc),
            end=datetime(2023, 3, 31, tzinfo=timezone.utc),
            anchor_property="score",
            group_by=["score", "position"],
        ),
        property_names=["score", "position"],
        group_filters={"score": ["selected"], "position": [position]},
    )


def test_selective_discovery_preserves_multiple_group_filters(db_session, project, monkeypatch):
    source_id, _ = _prepare(db_session, project, monkeypatch)
    _add_position_cache(db_session, source_id)

    def discover(position):
        return _discover_with_position(db_session, project, position)

    selected = discover("guard")
    assert [row.source_ref_id for row in selected] == [source_id]
    assert discover("forward") == []
    monkeypatch.setattr(cohort, "MAX_SELECTIVE_CANDIDATES", 0)
    assert discover("guard") == selected
    assert discover("forward") == []


def test_selective_discovery_checks_every_group_field(
    engine, owner_engine, access_fixture, monkeypatch
):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        source_id, _ = _prepare(session, project, monkeypatch)
        other_source, protected_entity = _prepare(session, project, monkeypatch)
        other_cache = session.exec(
            select(EntityTimeSeriesCache).where(EntityTimeSeriesCache.source_ref_id == other_source)
        ).one()
        other_cache.value_string = ["other"]
        session.add(other_cache)
        session.commit()
        _add_position_cache(session, source_id)
        requirement = intern_requirements(
            session,
            project.id,
            AccessRequirements(
                frozenset({ScopeRequirement(fixture.dimension, frozenset({fixture.first}))})
            ),
        )
        session.commit()

    def discover():
        with (
            tenant_scope(fixture.tenant),
            principal_scope(fixture.principal),
            Session(engine) as session,
        ):
            return _discover_with_position(session, project, "guard")

    assert [row.source_ref_id for row in discover()] == [source_id]
    with Session(owner_engine) as session:
        session.execute(
            text(
                "UPDATE entity_timeseries_cache SET entity_id=:entity "
                "WHERE source_ref_id=:source AND property_name='position'"
            ),
            {"source": source_id, "entity": protected_entity},
        )
        session.execute(
            text(
                "INSERT INTO lodge_private.property_rule_contributions "
                "(project_id,target_kind,target_id,property_name,rule_id,tuple_id) "
                "VALUES (:project,'entity',:entity,'position',:rule,:requirement)"
            ),
            {
                "project": project.id,
                "entity": protected_entity,
                "rule": uuid.uuid4(),
                "requirement": requirement,
            },
        )
        session.commit()
    with (
        tenant_scope(fixture.tenant),
        principal_scope(fixture.principal),
        Session(engine) as session,
    ):
        assert (
            session.execute(
                text(
                    "SELECT count(*) FROM entity_timeseries_cache "
                    "WHERE source_ref_id=:source AND property_name='position'"
                ),
                {"source": source_id},
            ).scalar_one()
            == 0
        )
    with pytest.raises(ValueError, match="complete normalized time-series coverage"):
        discover()
    # Isolate the group joins after proving the normal coverage guard fails closed.
    monkeypatch.setattr(cohort, "_assert_complete_normalized_coverage", lambda *a, **kw: None)
    assert discover() == []


def test_overflow_fallback_rechecks_access_after_candidate_probe(
    engine, owner_engine, access_fixture, monkeypatch
):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        _, entity_id = _prepare(session, project, monkeypatch)
        requirement = intern_requirements(
            session,
            project.id,
            AccessRequirements(
                frozenset({ScopeRequirement(fixture.dimension, frozenset({fixture.first}))})
            ),
        )
        session.commit()

    monkeypatch.setattr(cohort, "MAX_SELECTIVE_CANDIDATES", 0)
    changed = False

    def restrict_before_fallback(_connection, _cursor, statement, _parameters, _context, _many):
        nonlocal changed
        if changed or "FROM entity_timeseries_cache anchor" not in statement:
            return
        changed = True
        with Session(owner_engine) as session:
            session.execute(
                text(
                    "INSERT INTO lodge_private.property_rule_contributions "
                    "(project_id,target_kind,target_id,property_name,rule_id,tuple_id) "
                    "VALUES (:project,'entity',:entity,'score',:rule,:requirement)"
                ),
                {
                    "project": project.id,
                    "entity": entity_id,
                    "rule": uuid.uuid4(),
                    "requirement": requirement,
                },
            )
            session.commit()

    event.listen(engine, "before_cursor_execute", restrict_before_fallback)
    try:
        with (
            tenant_scope(fixture.tenant),
            principal_scope(fixture.principal),
            Session(engine) as session,
        ):
            assert _discover(session, project, ["selected"]) == []
    finally:
        event.remove(engine, "before_cursor_execute", restrict_before_fallback)
    assert changed
