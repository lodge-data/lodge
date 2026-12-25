"""Bounded live degrade + Main-only cache correctness for property facets.

Covers a connection held for over an hour by the ranged-bounds facet query on a
very large project, and the fix: a
per-statement timeout that degrades instead of hanging
(``backend.modules.ontology.property_values.facets.project_property_facets``,
``backend.api.network.entity_facets.projected_property_facets``), plus the
precomputed, per-property, keyset-paginated and resumable cache that removes
the need to run the live aggregation at all for the common case
(``backend.modules.ontology.property_values.facet_summary``).
"""

from __future__ import annotations

import uuid as uuid_module
from contextlib import contextmanager

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import OperationalError
from sqlmodel import Session, col, select

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.knowledge.ontology_property_facet_summary import (
    OntologyPropertyFacetSummary,
)
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.property_values.facet_summary import (
    mark_project_facet_summary_dirty,
    refresh_project_facet_summary,
)
from backend.modules.ontology.property_values.facets import project_property_facets
from backend.modules.permissions import add_member
from backend.modules.permissions.disclosure import public_disclosure
from backend.modules.project_branches.compaction_pacing import CompactionPacer
from backend.tests.api.ontology.test_ontology_entity_property_filters import (
    _add_entity,
    _seed_schools,
)
from backend.tests.support.acting_person import acting_as
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    owner_role,
    restrict_entity,
    restrict_operation,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture(autouse=True)
def _project_tenant(request: pytest.FixtureRequest):
    """Requests always carry their tenant; the operation gates are tenant-scoped."""

    if "project" not in request.fixturenames:
        yield
        return
    project = request.getfixturevalue("project")
    with tenant_scope(project.tenant_id):
        yield


def _unpaced() -> CompactionPacer:
    return CompactionPacer.unpaced(batch_rows=10_000)


def _timeout_error() -> OperationalError:
    return OperationalError(
        "SELECT 1", {}, Exception("canceling statement due to statement timeout")
    )


@contextmanager
def _bounded_statement_always_times_out(_session, _timeout_ms):
    raise _timeout_error()
    yield  # pragma: no cover - unreachable, keeps this a generator


def _nth_call_times_out(*n: int):
    """Real ``bounded_statement``, except the calls numbered in ``n`` (1-indexed) time out."""

    from backend.modules.project_branches.main_references import (
        bounded_statement as real_bounded_statement,
    )

    calls = {"i": 0}

    @contextmanager
    def fake(session, timeout_ms):
        calls["i"] += 1
        if calls["i"] in n:
            raise _timeout_error()
        with real_bounded_statement(session, timeout_ms):
            yield

    return fake


# ---------------------------------------------------------------------------
# Live path: bounded, degrades instead of hanging. Unaffected by the cache
# redesign -- these exercise project_property_facets' own two statements.
# ---------------------------------------------------------------------------


def test_live_timeout_degrades_with_pending_flags_instead_of_hanging_or_erroring(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_schools(db_session, project)
    monkeypatch.setattr(
        "backend.modules.project_branches.main_references.bounded_statement",
        _bounded_statement_always_times_out,
    )

    result = project_property_facets(
        db_session,
        project.id,
        use_cache=False,
    )

    assert result["partial"] is True
    assert result["source"] == "live"
    by_key = {row["key"]: row for row in result["filterable_properties"]}
    assert set(by_key) == {"state", "enrollment", "founded", "accredited"}
    for row in by_key.values():
        assert row["pending"] is True
        assert "count" not in row
        assert "top_values" not in row
        assert "min" not in row


def test_only_the_text_aggregate_timing_out_still_returns_ranged_bounds(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The two grouped statements are independent: one hanging must not sink the other."""

    _seed_schools(db_session, project)
    monkeypatch.setattr(
        "backend.modules.project_branches.main_references.bounded_statement",
        _nth_call_times_out(2),
    )

    result = project_property_facets(
        db_session,
        project.id,
        use_cache=False,
    )

    assert result["partial"] is True
    by_key = {row["key"]: row for row in result["filterable_properties"]}
    assert by_key["enrollment"]["count"] == 2
    assert by_key["founded"]["count"] == 2
    assert by_key["state"]["pending"] is True
    assert by_key["accredited"]["pending"] is True


# ---------------------------------------------------------------------------
# Cache: eligibility, correctness, and the per-property, resumable refresh.
# ---------------------------------------------------------------------------


def test_cache_hit_matches_live_and_reports_source_and_freshness(
    db_session: Session, project: Project
) -> None:
    _seed_schools(db_session, project)

    live = project_property_facets(
        db_session,
        project.id,
        use_cache=False,
    )
    report = refresh_project_facet_summary(db_session, project.id, pacer=_unpaced())
    db_session.commit()
    assert report.refreshed > 0
    assert report.in_progress == 0

    cached = project_property_facets(
        db_session,
        project.id,
    )

    assert cached["source"] == "cache"
    assert cached["partial"] is False
    assert cached["stale"] is False
    assert cached["as_of"] is not None
    live_by_key = {row["key"]: row for row in live["filterable_properties"]}
    cached_by_key = {row["key"]: row for row in cached["filterable_properties"]}
    assert set(live_by_key) == set(cached_by_key)
    for key, live_row in live_by_key.items():
        cached_row = cached_by_key[key]
        assert cached_row["count"] == live_row["count"]
        assert cached_row.get("min") == live_row.get("min")
        assert cached_row.get("max") == live_row.get("max")
        assert cached_row.get("top_values") == live_row.get("top_values")


def _restricted_school(db_session: Session, project: Project, *, salary: str) -> tuple:
    """A school record only readers holding the ``staff`` key may read."""

    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id, project_id=project.id, name="salary", value_type="number"
        )
    )
    db_session.commit()
    entity = _add_entity(
        db_session, project, name="Restricted School", properties={"salary": salary}
    )
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_entity(db_session, defined, entity.id, "staff")
    return entity, defined


def _refresh_as_system(db_session: Session, project: Project):
    """The worker refreshes the shared summary on the system connection."""

    with owner_role(db_session):
        report = refresh_project_facet_summary(db_session, project.id, pacer=_unpaced())
    db_session.commit()
    return report


def _salary_count(result: dict) -> int | None:
    row = {r["key"]: r for r in result["filterable_properties"]}.get("salary")
    return None if row is None else row.get("count")


def test_a_restricted_record_never_reaches_an_uncleared_caller_through_the_cache(
    db_session: Session, project: Project, normal_user: User
) -> None:
    """The shared summary counts every record; only a fully cleared caller is served it."""

    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    _seed_schools(db_session, project)
    _entity, defined = _restricted_school(db_session, project, salary="100000")
    report = _refresh_as_system(db_session, project)
    assert report.in_progress == 0
    reader = AccessPrincipal("user", str(normal_user.id))

    with tenant_scope(project.tenant_id), principal_scope(reader):
        uncleared = project_property_facets(db_session, project.id)
    assert uncleared["source"] == "live"
    assert _salary_count(uncleared) is None

    grant_principal(db_session, defined, reader, "staff")
    with tenant_scope(project.tenant_id), principal_scope(reader):
        cleared = project_property_facets(db_session, project.id)
        cleared_live = project_property_facets(db_session, project.id, use_cache=False)
    assert cleared["source"] == "cache"
    assert _salary_count(cleared) == 1
    assert _salary_count(cleared_live) == 1


def test_a_record_restricted_after_the_cache_was_built_is_not_served_from_it(
    db_session: Session, project: Project, normal_user: User
) -> None:
    """Restricting a record after a refresh makes the cache ineligible at once.

    No fingerprint or timestamp is involved: eligibility asks, on every read,
    whether the caller can read every access tuple of the project.
    """

    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    _seed_schools(db_session, project)
    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id, project_id=project.id, name="salary", value_type="number"
        )
    )
    db_session.commit()
    entity = _add_entity(db_session, project, name="Future Restricted", properties={"salary": "1"})
    _refresh_as_system(db_session, project)
    reader = AccessPrincipal("user", str(normal_user.id))
    with tenant_scope(project.tenant_id), principal_scope(reader):
        before = project_property_facets(db_session, project.id)
    assert before["source"] == "cache"
    assert _salary_count(before) == 1

    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_entity(db_session, defined, entity.id, "staff")
    with tenant_scope(project.tenant_id), principal_scope(reader):
        after = project_property_facets(db_session, project.id)
    assert after["source"] == "live"
    assert _salary_count(after) is None


def test_an_aggregate_only_restriction_hides_the_record_from_facets_but_not_from_reads(
    db_session: Session, project: Project, normal_user: User
) -> None:
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    _seed_schools(db_session, project)
    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id, project_id=project.id, name="salary", value_type="number"
        )
    )
    db_session.commit()
    restricted = _add_entity(db_session, project, name="No Aggregates", properties={"salary": "7"})
    defined = define_dimension(db_session, project, "team", ["analyst"])
    restrict_operation(db_session, defined, "entity", restricted.id, "aggregate", "analyst")
    reader = AccessPrincipal("user", str(normal_user.id))

    with tenant_scope(project.tenant_id), principal_scope(reader):
        facets = project_property_facets(db_session, project.id, use_cache=False)
        readable = db_session.scalar(
            sa.text("SELECT count(*) FROM entities WHERE id = :id"), {"id": restricted.id}
        )
    assert readable == 1
    assert _salary_count(facets) is None

    grant_principal(db_session, defined, reader, "analyst")
    with tenant_scope(project.tenant_id), principal_scope(reader):
        granted = project_property_facets(db_session, project.id, use_cache=False)
    assert _salary_count(granted) == 1


def test_a_property_aggregate_restriction_withholds_only_that_property(
    db_session: Session, project: Project, normal_user: User
) -> None:
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    _seed_schools(db_session, project)
    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id, project_id=project.id, name="salary", value_type="number"
        )
    )
    db_session.commit()
    restricted = _add_entity(
        db_session, project, name="Field Restricted", properties={"salary": "9", "state": "MN"}
    )
    defined = define_dimension(db_session, project, "team", ["analyst"])
    restrict_operation(
        db_session,
        defined,
        "entity",
        restricted.id,
        "aggregate",
        "analyst",
        property_name="salary",
    )
    reader = AccessPrincipal("user", str(normal_user.id))
    with tenant_scope(project.tenant_id), principal_scope(reader):
        facets = project_property_facets(db_session, project.id, use_cache=False)
    assert _salary_count(facets) is None
    assert "MN" in _state_values(facets)


def test_a_public_read_requires_embed_and_never_reads_the_shared_cache(
    db_session: Session, project: Project, normal_user: User
) -> None:
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    _seed_schools(db_session, project)
    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id, project_id=project.id, name="salary", value_type="number"
        )
    )
    db_session.commit()
    not_public = _add_entity(db_session, project, name="Internal", properties={"salary": "3"})
    defined = define_dimension(db_session, project, "release", ["public"])
    restrict_operation(db_session, defined, "entity", not_public.id, "embed", "public")
    _refresh_as_system(db_session, project)
    reader = AccessPrincipal("user", str(normal_user.id))

    with tenant_scope(project.tenant_id), principal_scope(reader):
        signed_in = project_property_facets(db_session, project.id, use_cache=False)
    assert _salary_count(signed_in) == 1

    with tenant_scope(project.tenant_id), principal_scope(reader), public_disclosure():
        public = project_property_facets(db_session, project.id)
    assert public["source"] == "live"
    assert _salary_count(public) is None


def test_an_empty_visible_population_yields_empty_facets(
    db_session: Session, project: Project, normal_user: User
) -> None:
    """Facets never fall back to the project population when nothing is visible."""

    _seed_schools(db_session, project)
    defined = define_dimension(db_session, project, "team", ["staff"])
    for entity in db_session.exec(select(Entity).where(col(Entity.project_id) == project.id)):
        restrict_entity(db_session, defined, entity.id, "staff")
    _refresh_as_system(db_session, project)
    reader = AccessPrincipal("user", str(normal_user.id))
    with tenant_scope(project.tenant_id), principal_scope(reader):
        facets = project_property_facets(db_session, project.id)
    assert facets["source"] == "live"
    assert facets["filterable_properties"] == []


def test_branch_scope_never_serves_mains_cache(db_session: Session, project: Project) -> None:
    _seed_schools(db_session, project)
    refresh_project_facet_summary(db_session, project.id, pacer=_unpaced())
    db_session.commit()
    on_main = project_property_facets(
        db_session,
        project.id,
    )
    assert on_main["source"] == "cache"

    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Other")
    db_session.add(branch)
    db_session.commit()
    with selected_branch_scope(branch.id):
        on_branch = project_property_facets(
            db_session,
            project.id,
        )
    assert on_branch["source"] == "live"


def _state_values(result: dict) -> set[str]:
    by_key = {row["key"]: row for row in result["filterable_properties"]}
    return {item["value"] for item in by_key.get("state", {}).get("top_values", [])}


def test_a_project_without_access_tuples_serves_every_caller_from_the_cache(
    db_session: Session, project: Project, normal_user: User
) -> None:
    _seed_schools(db_session, project)
    _refresh_as_system(db_session, project)

    for principal in (
        AccessPrincipal("user", str(normal_user.id)),
        AccessPrincipal("guest", str(uuid_module.uuid4())),
    ):
        with tenant_scope(project.tenant_id), principal_scope(principal):
            served = project_property_facets(db_session, project.id)
        assert served["source"] == "cache"
        assert _state_values(served) == {"WI", "IL"}


def test_stale_dirty_row_is_still_served_with_as_of_after_being_marked_dirty(
    db_session: Session, project: Project
) -> None:
    """A dirtying write (e.g. a merge) never blocks a request; the stale row is served.

    A merge promotes/folds rows into Main, which can only add or fold data
    Main did not already count -- so a stale-but-complete row may
    undercount, never leak: only callers cleared for every access tuple of
    the project are served it.
    """

    _seed_schools(db_session, project)
    report = refresh_project_facet_summary(db_session, project.id, pacer=_unpaced())
    db_session.commit()
    assert report.in_progress == 0

    before = project_property_facets(
        db_session,
        project.id,
    )
    before_state_count = {r["key"]: r for r in before["filterable_properties"]}["state"]["count"]

    mark_project_facet_summary_dirty(db_session, project.id)
    db_session.commit()

    result = project_property_facets(
        db_session,
        project.id,
    )
    # Still served from cache, dirty and all -- never blocked.
    assert result["source"] == "cache"
    assert result["stale"] is True
    assert result["as_of"] is not None
    by_key = {row["key"]: row for row in result["filterable_properties"]}
    assert by_key["state"]["count"] == before_state_count

    # A refresh clears dirty and republishes (unchanged data here, but
    # proves the recompute path runs and clears staleness).
    refresh_project_facet_summary(db_session, project.id, pacer=_unpaced())
    db_session.commit()
    caught_up = project_property_facets(
        db_session,
        project.id,
    )
    assert caught_up["stale"] is False


# ---------------------------------------------------------------------------
# Text facets: cache and live must agree, including values over 512 bytes.
# ---------------------------------------------------------------------------


def test_cached_top_values_include_values_over_512_bytes_matching_live(
    db_session: Session, project: Project
) -> None:
    """The cache must not diverge from live by silently excluding long values.

    A first cut rode ix_ontology_prop_values_text_exact_short, whose
    partial predicate excludes any value over 512 bytes -- the redesign
    uses ix_ontology_prop_values_text (keyed on md5(value_text)) instead,
    which covers every value regardless of length.
    """

    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id, project_id=project.id, name="bio", value_type="string"
        )
    )
    db_session.commit()
    long_value = "x" * 600
    assert len(long_value.encode("utf-8")) > 512
    # The long value is the top (most common) one; a length-filtered cache
    # would both undercount and omit it from top_values.
    for index in range(3):
        _add_entity(db_session, project, name=f"Long Bio {index}", properties={"bio": long_value})
    _add_entity(db_session, project, name="Short Bio", properties={"bio": "short"})

    live = project_property_facets(
        db_session,
        project.id,
        use_cache=False,
    )
    live_bio = {r["key"]: r for r in live["filterable_properties"]}["bio"]
    assert live_bio["count"] == 4
    assert {v["value"]: v["count"] for v in live_bio["top_values"]}[long_value] == 3

    report = refresh_project_facet_summary(db_session, project.id, pacer=_unpaced())
    db_session.commit()
    assert report.in_progress == 0

    cached = project_property_facets(
        db_session,
        project.id,
    )
    assert cached["source"] == "cache"
    cached_bio = {r["key"]: r for r in cached["filterable_properties"]}["bio"]
    assert cached_bio["count"] == live_bio["count"]
    assert {v["value"]: v["count"] for v in cached_bio["top_values"]} == {
        v["value"]: v["count"] for v in live_bio["top_values"]
    }
    assert long_value in {v["value"] for v in cached_bio["top_values"]}


# ---------------------------------------------------------------------------
# Partial cache hits: serve what is cached, take the live path only for the
# properties the cache cannot answer -- never the whole request.
# ---------------------------------------------------------------------------


def test_a_property_never_refreshed_does_not_discard_the_rest_of_the_cache_hit(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_schools(db_session, project)
    refresh_project_facet_summary(db_session, project.id, pacer=_unpaced())
    db_session.commit()

    # A new property appears after the refresh -- it has no cache row at all.
    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id, project_id=project.id, name="notes", value_type="string"
        )
    )
    db_session.commit()
    _add_entity(db_session, project, name="Noted School", properties={"notes": "a note"})

    calls: list[set[str]] = []
    import backend.modules.ontology.property_values.facets as facets_module

    real_live = facets_module._live_property_facets

    def recording_live(session, project_id, *, selected, **kwargs):
        calls.append({d.name for d in selected})
        return real_live(session, project_id, selected=selected, **kwargs)

    monkeypatch.setattr(facets_module, "_live_property_facets", recording_live)

    result = project_property_facets(
        db_session,
        project.id,
    )

    assert result["source"] == "mixed"
    by_key = {row["key"]: row for row in result["filterable_properties"]}
    # "accredited" never has an observed value in _seed_schools; both live
    # and cache correctly omit a zero-count property, so it is absent here
    # too -- this checks the properties that actually carry data.
    assert set(by_key) == {"state", "enrollment", "founded", "notes"}
    assert by_key["notes"]["count"] == 1
    assert by_key["state"]["count"] == 2  # served from cache, still correct
    # The live path ran exactly once, scoped to only the uncached property --
    # never re-deriving the four properties the cache already answered.
    assert calls == [{"notes"}]


def test_partial_hit_reports_pending_true_only_when_the_live_fallback_also_degrades(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_schools(db_session, project)
    refresh_project_facet_summary(db_session, project.id, pacer=_unpaced())
    db_session.commit()
    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id, project_id=project.id, name="notes", value_type="string"
        )
    )
    db_session.commit()
    _add_entity(db_session, project, name="Noted School", properties={"notes": "a note"})

    monkeypatch.setattr(
        "backend.modules.project_branches.main_references.bounded_statement",
        _bounded_statement_always_times_out,
    )

    result = project_property_facets(
        db_session,
        project.id,
    )
    assert result["source"] == "mixed"
    assert result["partial"] is True
    by_key = {row["key"]: row for row in result["filterable_properties"]}
    assert by_key["notes"]["pending"] is True
    assert by_key["state"]["count"] == 2  # the cached properties are unaffected


# ---------------------------------------------------------------------------
# Refresh mechanics: chunked, resumable, per-chunk pacing/timeout.
# ---------------------------------------------------------------------------


def test_a_timed_out_chunk_is_read_again_in_a_smaller_chunk_and_publishes(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cold cache can push one chunk past its deadline; the pass still converges."""

    _seed_schools(db_session, project)
    monkeypatch.setattr(
        "backend.modules.project_branches.main_references.bounded_statement",
        _nth_call_times_out(2),
    )
    paid: list[float] = []

    class _RecordingPacer:
        def after_batch(self, ios, checkpoint):
            paid.append(ios)

    report = refresh_project_facet_summary(db_session, project.id, pacer=_RecordingPacer())
    db_session.commit()

    assert report.in_progress == 0
    assert report.refreshed == 4
    # The cancelled attempt read from disk too, so it paid the pacer.
    assert len(paid) == 5


def test_the_pacer_never_waits_inside_an_open_transaction(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pause can last minutes; an open read would hold its locks and snapshot throughout.

    Covers a finished chunk and a timed-out one (the savepoint rollback path).
    """

    _seed_schools(db_session, project)
    monkeypatch.setattr(
        "backend.modules.project_branches.main_references.bounded_statement",
        _nth_call_times_out(2),
    )
    open_during_pause: list[bool] = []

    class _RecordingPacer:
        def after_batch(self, ios, checkpoint):
            open_during_pause.append(db_session.in_transaction())

    report = refresh_project_facet_summary(db_session, project.id, pacer=_RecordingPacer())
    db_session.commit()

    assert report.refreshed == 4
    assert len(open_during_pause) == 5
    assert not any(open_during_pause), open_during_pause


def test_refresh_is_chunked_and_a_timed_out_chunk_leaves_other_properties_fresh(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_schools(db_session, project)
    # Every chunk size the second property tries (CHUNK_ROWS, a quarter of
    # it, then the floor) times out; the rest of the pass continues.
    monkeypatch.setattr(
        "backend.modules.project_branches.main_references.bounded_statement",
        _nth_call_times_out(2, 3, 4),
    )

    report = refresh_project_facet_summary(db_session, project.id, pacer=_unpaced())
    db_session.commit()

    assert report.in_progress == 1
    assert report.refreshed == 3  # the other three properties still publish
    rows = {
        row.property_name: row
        for row in db_session.exec(
            select(OntologyPropertyFacetSummary).where(
                col(OntologyPropertyFacetSummary.project_id) == project.id,
                col(OntologyPropertyFacetSummary.policy_scope) == "sensitive",
            )
        ).all()
    }
    incomplete = [name for name, row in rows.items() if not row.complete]
    assert len(incomplete) == 1
    complete = [name for name, row in rows.items() if row.complete]
    assert len(complete) == 3
    assert all(not rows[name].dirty for name in complete)
    assert rows[incomplete[0]].dirty is True


def test_a_timeout_on_an_already_complete_property_preserves_its_published_row(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A property that already published must keep it, byte-for-byte, on a timeout.

    Distinct from the never-refreshed case (nothing to lose): this is the
    scenario the redesign is actually for -- an interrupted or timed-out
    chunk must never touch what was already published.
    """

    _seed_schools(db_session, project)
    first = refresh_project_facet_summary(db_session, project.id, pacer=_unpaced())
    db_session.commit()
    assert first.in_progress == 0
    before = {
        row.property_name: (row.id, row.count, row.computed_at)
        for row in db_session.exec(
            select(OntologyPropertyFacetSummary).where(
                col(OntologyPropertyFacetSummary.project_id) == project.id,
                col(OntologyPropertyFacetSummary.policy_scope) == "sensitive",
            )
        ).all()
    }
    assert before
    assert all(
        row.complete
        for row in db_session.exec(
            select(OntologyPropertyFacetSummary).where(
                col(OntologyPropertyFacetSummary.project_id) == project.id
            )
        ).all()
    )

    db_session.execute(
        sa.update(OntologyPropertyFacetSummary)
        .where(col(OntologyPropertyFacetSummary.project_id) == project.id)
        .values(dirty=True)
    )
    db_session.commit()
    monkeypatch.setattr(
        "backend.modules.project_branches.main_references.bounded_statement",
        _bounded_statement_always_times_out,
    )

    second = refresh_project_facet_summary(db_session, project.id, pacer=_unpaced())
    db_session.commit()

    assert second.refreshed == 0
    assert second.in_progress == len(before)
    after = {
        row.property_name: (row.id, row.count, row.computed_at)
        for row in db_session.exec(
            select(OntologyPropertyFacetSummary).where(
                col(OntologyPropertyFacetSummary.project_id) == project.id,
                col(OntologyPropertyFacetSummary.policy_scope) == "sensitive",
            )
        ).all()
    }
    assert after == before  # untouched: same row ids, published values, computed_at
    rows = db_session.exec(
        select(OntologyPropertyFacetSummary).where(
            col(OntologyPropertyFacetSummary.project_id) == project.id
        )
    ).all()
    assert all(row.dirty for row in rows)
    # Still complete (and thus still servable stale-with-as_of) throughout
    # the failed recompute attempt.
    assert all(row.complete for row in rows)


def test_a_refresh_resumes_only_the_properties_still_dirty(
    db_session: Session, project: Project
) -> None:
    """The retry-optimization that makes an interrupted refresh cheap to resume."""

    _seed_schools(db_session, project)
    first = refresh_project_facet_summary(db_session, project.id, pacer=_unpaced())
    db_session.commit()
    assert first.refreshed > 0

    # Nothing dirty: a second call does no work at all.
    second = refresh_project_facet_summary(db_session, project.id, pacer=_unpaced())
    db_session.commit()
    assert second.refreshed == 0

    db_session.execute(
        sa.update(OntologyPropertyFacetSummary)
        .where(
            col(OntologyPropertyFacetSummary.project_id) == project.id,
            col(OntologyPropertyFacetSummary.property_name) == "state",
        )
        .values(dirty=True)
    )
    db_session.commit()
    third = refresh_project_facet_summary(db_session, project.id, pacer=_unpaced())
    db_session.commit()
    assert third.refreshed == 1  # "state", nothing else


def test_refresh_calls_the_pacer_once_per_chunk(db_session: Session, project: Project) -> None:
    _seed_schools(db_session, project)
    calls: list[float] = []

    class _RecordingPacer:
        def after_batch(self, ios, checkpoint):
            calls.append(ios)

    refresh_project_facet_summary(db_session, project.id, pacer=_RecordingPacer())
    db_session.commit()

    # 4 properties, each finishing in exactly one chunk on this tiny
    # fixture (well under CHUNK_ROWS).
    assert len(calls) == 4
    assert all(ios > 0 for ios in calls)


def test_two_refreshes_for_the_same_project_coalesce_to_one(
    db_session: Session, project: Project
) -> None:
    """The advisory lock: a refresh already in flight makes a second call a no-op.

    Session-level advisory locks are per-CONNECTION, not per-transaction, and
    reentrant on the connection that already holds one -- so this must hold
    the lock on a genuinely separate connection to prove the second refresh
    (on ``db_session``'s own connection) is actually blocked by another
    session, not just re-acquiring its own lock.
    """

    _seed_schools(db_session, project)
    key = (0x66616373 << 32) | (project.id.int & 0xFFFFFFFF)
    bind = db_session.get_bind()
    engine = bind.engine if hasattr(bind, "engine") else bind
    other_connection = engine.connect()
    try:
        held = other_connection.execute(
            sa.text("SELECT pg_try_advisory_lock(:key)"), {"key": key}
        ).scalar_one()
        assert held is True
        report = refresh_project_facet_summary(db_session, project.id, pacer=_unpaced())
    finally:
        other_connection.execute(sa.text("SELECT pg_advisory_unlock(:key)"), {"key": key})
        other_connection.close()
    assert report.skipped_locked is True
    assert report.refreshed == 0


def test_mark_project_facet_summary_dirty_marks_every_row(
    db_session: Session, project: Project
) -> None:
    _seed_schools(db_session, project)
    refresh_project_facet_summary(db_session, project.id, pacer=_unpaced())
    db_session.commit()

    rows_marked = mark_project_facet_summary_dirty(db_session, project.id)
    db_session.commit()

    assert rows_marked > 0
    rows = db_session.exec(
        select(OntologyPropertyFacetSummary).where(
            col(OntologyPropertyFacetSummary.project_id) == project.id
        )
    ).all()
    assert rows and all(row.dirty for row in rows)


def test_chunked_scan_across_a_tiny_chunk_size_matches_an_unbounded_live_count(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Forces many chunks on a small fixture and checks the merged result against live.

    A real multi-million-row proof (with EXPLAIN evidence that a chunk
    statement is an index range scan, not a sequential scan) is run
    separately as a scratch benchmark -- too slow for the suite. This
    proves the *merge logic* (boundary handling across many small chunks,
    including duplicate values straddling a chunk boundary) is exact by
    forcing CHUNK_ROWS down to 3 against 11 rows of a single number
    property with a repeated value at the boundary.
    """

    import backend.modules.ontology.property_values.facet_summary as facet_summary_module

    monkeypatch.setattr(facet_summary_module, "CHUNK_ROWS", 3)

    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id, project_id=project.id, name="score", value_type="number"
        )
    )
    db_session.commit()
    # Values chosen so several share the same value_number (a tie straddling
    # whatever chunk boundary a CHUNK_ROWS=3 scan lands on).
    values = [10, 10, 10, 20, 20, 30, 40, 40, 40, 40, 50]
    for index, value in enumerate(values):
        _add_entity(db_session, project, name=f"Scored {index}", properties={"score": str(value)})

    live = project_property_facets(
        db_session,
        project.id,
        use_cache=False,
    )
    live_score = {r["key"]: r for r in live["filterable_properties"]}["score"]
    assert live_score["count"] == len(values)
    assert live_score["min"] == 10.0
    assert live_score["max"] == 50.0

    report = refresh_project_facet_summary(db_session, project.id, pacer=_unpaced())
    db_session.commit()
    assert report.in_progress == 0

    row = db_session.exec(
        select(OntologyPropertyFacetSummary).where(
            col(OntologyPropertyFacetSummary.project_id) == project.id,
            col(OntologyPropertyFacetSummary.policy_scope) == "sensitive",
            col(OntologyPropertyFacetSummary.property_name) == "score",
        )
    ).one()
    assert row.complete is True
    assert row.count == len(values)
    assert float(row.min_number) == 10.0
    assert float(row.max_number) == 50.0


def test_two_tenant_arms_merge_correctly_when_both_have_data(
    db_session: Session, project: Project
) -> None:
    """``tenant_id IS NULL OR tenant_id = :tenant`` is answered by two index arms.

    The fixture's own entities/values all carry ``project.tenant_id`` (the
    normal, non-NULL case); this test forces some rows of the SAME
    property onto the other arm (tenant_id IS NULL, a legacy/pre-migration
    shape the column still supports) so the UNION ALL actually has to
    interleave real data from both arms, not just tolerate one being
    empty -- proving the merged (key, id) order across arms is correct,
    not just that the query doesn't error when one side is trivially empty.
    """

    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id, project_id=project.id, name="score", value_type="number"
        )
    )
    db_session.commit()
    # Normal path: tenant_id stamped from the entity/project (arm 2).
    tenanted_values = [10, 30, 50, 70, 90]
    for index, value in enumerate(tenanted_values):
        _add_entity(db_session, project, name=f"Tenanted {index}", properties={"score": str(value)})
    # Force a few rows onto the other arm (tenant_id IS NULL) for the same
    # property, interleaved in value order with the tenanted ones above.
    null_tenant_values = [20, 40, 60, 80, 100]
    for index, value in enumerate(null_tenant_values):
        entity = _add_entity(db_session, project, name=f"NullTenant {index}", properties={})
        db_session.add(
            OntologyPropertyValue(
                tenant_id=None,
                project_id=project.id,
                target_kind="entity",
                entity_id=entity.id,
                property_name="score",
                value_type="number",
                raw_text=str(value),
                value_number=value,
            )
        )
    db_session.commit()

    live = project_property_facets(
        db_session,
        project.id,
        use_cache=False,
    )
    live_score = {r["key"]: r for r in live["filterable_properties"]}["score"]
    assert live_score["count"] == 10
    assert live_score["min"] == 10.0
    assert live_score["max"] == 100.0

    report = refresh_project_facet_summary(db_session, project.id, pacer=_unpaced())
    db_session.commit()
    assert report.in_progress == 0

    row = db_session.exec(
        select(OntologyPropertyFacetSummary).where(
            col(OntologyPropertyFacetSummary.project_id) == project.id,
            col(OntologyPropertyFacetSummary.policy_scope) == "sensitive",
            col(OntologyPropertyFacetSummary.property_name) == "score",
        )
    ).one()
    assert row.complete is True
    assert row.count == 10
    assert float(row.min_number) == 10.0
    assert float(row.max_number) == 100.0


def test_a_single_value_spanning_many_chunks_terminates_and_counts_exactly(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every row shares one value: the (key, id) total order, not a special case.

    Round 3's design needed a dedicated "degenerate boundary" resolver for
    this -- a chunk landing entirely inside one huge tied-value run had no
    well-defined resume point on ``key`` alone. The (key, id) keyset
    position (id is the row's own primary key, always unique) makes every
    row's position in the scan unambiguous regardless of how many rows
    share the same value, so this is now just an ordinary multi-chunk scan
    -- this test proves it actually terminates (not an infinite loop
    re-fetching the same tied rows) and counts exactly.
    """

    import backend.modules.ontology.property_values.facet_summary as facet_summary_module

    monkeypatch.setattr(facet_summary_module, "CHUNK_ROWS", 3)

    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id, project_id=project.id, name="score", value_type="number"
        )
    )
    db_session.commit()
    # 20 rows, every single one the same value_number -- far more than
    # CHUNK_ROWS=3, so this alone spans at least 7 chunks.
    for index in range(20):
        _add_entity(db_session, project, name=f"Tied {index}", properties={"score": "42"})

    report = refresh_project_facet_summary(db_session, project.id, pacer=_unpaced())
    db_session.commit()

    assert report.in_progress == 0
    row = db_session.exec(
        select(OntologyPropertyFacetSummary).where(
            col(OntologyPropertyFacetSummary.project_id) == project.id,
            col(OntologyPropertyFacetSummary.policy_scope) == "sensitive",
            col(OntologyPropertyFacetSummary.property_name) == "score",
        )
    ).one()
    assert row.complete is True
    assert row.count == 20
    assert float(row.min_number) == 42.0
    assert float(row.max_number) == 42.0


def test_chunked_scan_resumes_across_multiple_refresh_invocations(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A property that cannot finish in one pass persists progress and resumes.

    A near-zero per-property wall-clock budget forces the first
    refresh() call to stop after its very first chunk; a second call with
    the same tiny budget must continue from the persisted cursor, not
    restart, and the final published values must match an unbounded live
    computation.
    """

    import backend.modules.ontology.property_values.facet_summary as facet_summary_module

    monkeypatch.setattr(facet_summary_module, "CHUNK_ROWS", 3)

    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id, project_id=project.id, name="score", value_type="number"
        )
    )
    db_session.commit()
    values = list(range(1, 13))  # 12 distinct values, 3-per-chunk => 4 chunks
    for index, value in enumerate(values):
        _add_entity(db_session, project, name=f"Scored {index}", properties={"score": str(value)})
    live = project_property_facets(
        db_session,
        project.id,
        use_cache=False,
    )
    live_score = {r["key"]: r for r in live["filterable_properties"]}["score"]

    passes = 0
    for _ in range(10):  # generous upper bound on how many passes this could take
        report = refresh_project_facet_summary(
            db_session,
            project.id,
            pacer=_unpaced(),
            # Deterministic instead of racing the clock: stop after exactly
            # one chunk per property per call, regardless of how fast a
            # chunk fetch actually runs.
            max_chunks_per_property=1,
        )
        db_session.commit()
        passes += 1
        if report.in_progress == 0:
            break
    assert passes > 1  # genuinely spanned more than one invocation

    row = db_session.exec(
        select(OntologyPropertyFacetSummary).where(
            col(OntologyPropertyFacetSummary.project_id) == project.id,
            col(OntologyPropertyFacetSummary.policy_scope) == "sensitive",
            col(OntologyPropertyFacetSummary.property_name) == "score",
        )
    ).one()
    assert row.complete is True
    assert row.count == live_score["count"]
    assert float(row.min_number) == live_score["min"]
    assert float(row.max_number) == live_score["max"]


def test_dirty_mark_mid_accumulation_discards_the_stale_pass(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A dirty-mark landing mid-accumulation of a re-refresh must not let
    that pass publish -- the mix of pre- and post-write chunks it would
    otherwise write is exactly the stale-forever bug the per-row
    ``dirty_generation`` compare-and-set exists to prevent.

    The row must already exist (dirty-marking is a no-op against a
    property with no row yet -- see the module docstring): an initial
    refresh completes normally first. More entities are then added (so
    the re-refresh needs multiple chunks), and a materialization write is
    simulated mid-accumulation of that re-refresh: it both adds one more
    entity (data the in-flight accumulator cannot have seen) and marks
    the property dirty (bumping its generation), the same two things a
    real property-index completion hook does together. The in-flight
    pass must discard rather than publish; the next full pass must
    publish the correct, post-write value.
    """

    import backend.modules.ontology.property_values.facet_summary as facet_summary_module

    monkeypatch.setattr(facet_summary_module, "CHUNK_ROWS", 3)

    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id, project_id=project.id, name="score", value_type="number"
        )
    )
    db_session.commit()
    for index, value in enumerate(range(1, 4)):  # 3 entities: one chunk, completes cleanly
        _add_entity(db_session, project, name=f"Scored {index}", properties={"score": str(value)})
    db_session.commit()
    initial_report = refresh_project_facet_summary(db_session, project.id, pacer=_unpaced())
    db_session.commit()
    assert initial_report.refreshed == 1  # complete now

    for index in range(4, 10):  # 6 more entities: now 3 chunks needed to re-refresh
        _add_entity(db_session, project, name=f"Scored {index}", properties={"score": str(index)})
    db_session.commit()
    from backend.modules.ontology.property_values.facet_summary import (
        mark_project_properties_facet_summary_dirty,
    )

    mark_project_properties_facet_summary_dirty(db_session, project.id, ["score"])
    db_session.commit()

    real_persist_progress = facet_summary_module._persist_progress
    concurrent_write_done = {"done": False}

    def _persist_progress_with_concurrent_write(
        session, project_id, policy_scope, definition, acc, cursor, captured_generation, **kwargs
    ):
        if not concurrent_write_done["done"]:
            # After chunk 1 of the RE-refresh is accumulated (in memory)
            # but before this pass's own progress write: a materialization
            # completes, writing one more entity AND marking the property
            # dirty again -- exactly what a real property-index completion
            # hook does. This is outside any bounded_statement savepoint,
            # so it is safe to write and commit here, the same as a
            # genuinely concurrent session would.
            concurrent_write_done["done"] = True
            _add_entity(session, project, name="Scored late", properties={"score": "999"})
            mark_project_properties_facet_summary_dirty(session, project_id, ["score"])
            session.commit()
        return real_persist_progress(
            session,
            project_id,
            policy_scope,
            definition,
            acc,
            cursor,
            captured_generation,
            **kwargs,
        )

    monkeypatch.setattr(
        facet_summary_module, "_persist_progress", _persist_progress_with_concurrent_write
    )

    first_report = refresh_project_facet_summary(db_session, project.id, pacer=_unpaced())
    db_session.commit()
    # The accumulation that overlapped the concurrent write must NOT have
    # published -- it shows up as in-progress (generation changed).
    assert "sensitive:score (generation changed)" in first_report.in_progress_properties
    assert first_report.in_progress >= 1

    row_after_first = db_session.exec(
        select(OntologyPropertyFacetSummary).where(
            col(OntologyPropertyFacetSummary.project_id) == project.id,
            col(OntologyPropertyFacetSummary.policy_scope) == "sensitive",
            col(OntologyPropertyFacetSummary.property_name) == "score",
        )
    ).one()
    # Never published a stale mixed value: still dirty, and its published
    # count is still the OLD (pre-re-refresh) value -- the discarded pass
    # never got to overwrite it with a partial mix.
    assert row_after_first.dirty is True
    assert row_after_first.progress_cursor is None  # reset by the concurrent dirty-mark
    assert row_after_first.count == 3

    monkeypatch.setattr(facet_summary_module, "_persist_progress", real_persist_progress)

    passes = 0
    for _ in range(10):
        report = refresh_project_facet_summary(db_session, project.id, pacer=_unpaced())
        db_session.commit()
        passes += 1
        if report.in_progress == 0:
            break

    live = project_property_facets(
        db_session,
        project.id,
        use_cache=False,
    )
    live_score = {r["key"]: r for r in live["filterable_properties"]}["score"]
    assert live_score["count"] == 10  # 3 initial + 6 more + 1 late-added

    row = db_session.exec(
        select(OntologyPropertyFacetSummary).where(
            col(OntologyPropertyFacetSummary.project_id) == project.id,
            col(OntologyPropertyFacetSummary.policy_scope) == "sensitive",
            col(OntologyPropertyFacetSummary.property_name) == "score",
        )
    ).one()
    assert row.complete is True
    assert row.dirty is False
    # The published value reflects the post-write state (10 entities,
    # max=999), not the stale 9-entity mix the discarded pass would have
    # published.
    assert row.count == 10 == live_score["count"]
    assert float(row.max_number) == 999.0 == live_score["max"]


def test_merge_during_a_pass_does_not_publish_stale(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A project-wide dirty-mark (a merge) landing mid-pass discards the
    same way a narrower property-index dirty-mark does."""

    import backend.modules.ontology.property_values.facet_summary as facet_summary_module

    monkeypatch.setattr(facet_summary_module, "CHUNK_ROWS", 3)

    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id, project_id=project.id, name="score", value_type="number"
        )
    )
    db_session.commit()
    for index, value in enumerate(range(1, 4)):  # one chunk, completes cleanly first
        _add_entity(db_session, project, name=f"Scored {index}", properties={"score": str(value)})
    db_session.commit()
    initial_report = refresh_project_facet_summary(db_session, project.id, pacer=_unpaced())
    db_session.commit()
    assert initial_report.refreshed == 1

    for index in range(4, 10):  # now 3 chunks needed to re-refresh
        _add_entity(db_session, project, name=f"Scored {index}", properties={"score": str(index)})
    db_session.commit()
    mark_project_facet_summary_dirty(db_session, project.id)
    db_session.commit()

    real_persist_progress = facet_summary_module._persist_progress
    merged = {"done": False}

    def _persist_progress_with_merge(
        session, project_id, policy_scope, definition, acc, cursor, captured_generation, **kwargs
    ):
        if not merged["done"]:
            merged["done"] = True
            mark_project_facet_summary_dirty(session, project_id)
            session.commit()
        return real_persist_progress(
            session,
            project_id,
            policy_scope,
            definition,
            acc,
            cursor,
            captured_generation,
            **kwargs,
        )

    monkeypatch.setattr(facet_summary_module, "_persist_progress", _persist_progress_with_merge)
    report = refresh_project_facet_summary(db_session, project.id, pacer=_unpaced())
    db_session.commit()
    # Same reasoning as the property-index case: the accumulation that
    # overlapped the merge's dirty-mark is discarded.
    assert "sensitive:score (generation changed)" in report.in_progress_properties
    assert report.in_progress >= 1

    monkeypatch.setattr(facet_summary_module, "_persist_progress", real_persist_progress)
    passes = 0
    for _ in range(10):
        report = refresh_project_facet_summary(db_session, project.id, pacer=_unpaced())
        db_session.commit()
        passes += 1
        if report.in_progress == 0:
            break

    row = db_session.exec(
        select(OntologyPropertyFacetSummary).where(
            col(OntologyPropertyFacetSummary.project_id) == project.id,
            col(OntologyPropertyFacetSummary.policy_scope) == "sensitive",
            col(OntologyPropertyFacetSummary.property_name) == "score",
        )
    ).one()
    assert row.complete is True
    assert row.dirty is False
    assert row.count == 9


def test_mark_stale_rows_dirty_backstop_catches_writers_that_never_hook(
    db_session: Session, project: Project
) -> None:
    """The staleness backstop marks an old, complete, never-explicitly
    -invalidated row dirty -- the safety net for a writer that does not
    hook the cache directly (see facet_summary.py's writer list)."""

    from datetime import timedelta

    from backend.models.base import utcnow
    from backend.modules.ontology.property_values.facet_summary import mark_stale_rows_dirty

    fresh = OntologyPropertyFacetSummary(
        project_id=project.id,
        property_name="fresh_prop",
        value_type="string",
        policy_scope="public",
        complete=True,
        dirty=False,
        count=1,
        computed_at=utcnow(),
    )
    stale = OntologyPropertyFacetSummary(
        project_id=project.id,
        property_name="stale_prop",
        value_type="string",
        policy_scope="public",
        complete=True,
        dirty=False,
        count=1,
        computed_at=utcnow() - timedelta(hours=25),
    )
    already_dirty = OntologyPropertyFacetSummary(
        project_id=project.id,
        property_name="already_dirty_prop",
        value_type="string",
        policy_scope="public",
        complete=True,
        dirty=True,
        dirty_generation=5,
        count=1,
        computed_at=utcnow() - timedelta(hours=48),
    )
    db_session.add_all([fresh, stale, already_dirty])
    db_session.commit()

    stale_generation_before = stale.dirty_generation
    marked = mark_stale_rows_dirty(db_session, older_than=timedelta(hours=24))
    db_session.commit()
    db_session.expire_all()

    assert marked == 1
    refreshed_fresh = db_session.get(OntologyPropertyFacetSummary, fresh.id)
    refreshed_stale = db_session.get(OntologyPropertyFacetSummary, stale.id)
    refreshed_dirty = db_session.get(OntologyPropertyFacetSummary, already_dirty.id)
    assert refreshed_fresh.dirty is False
    assert refreshed_stale.dirty is True
    assert refreshed_stale.dirty_generation == stale_generation_before + 1
    assert refreshed_stale.progress_cursor is None
    # Already-dirty rows are left alone -- nothing to backstop there; its
    # generation is untouched by this call.
    assert refreshed_dirty.dirty_generation == 5


def test_main_entity_property_write_marks_only_its_properties_dirty(
    db_session: Session, project: Project
) -> None:
    """``sync_entity_property_values`` (the service-layer write path most
    Main writers go through -- entity profile edits, ownership changes,
    the property_writeback node, etc.) marks the properties it actually
    changed dirty, and leaves an unrelated property's fresh row alone."""

    from backend.modules.ontology.property_values.service import sync_entity_property_values

    db_session.add_all(
        [
            OntologyPropertyDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="label",
                value_type="string",
            ),
            OntologyPropertyDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="untouched",
                value_type="string",
            ),
        ]
    )
    db_session.add_all(
        [
            OntologyPropertyFacetSummary(
                project_id=project.id,
                property_name="label",
                value_type="string",
                policy_scope=scope,
                complete=True,
                dirty=False,
                count=0,
            )
            for scope in ("public", "sensitive")
        ]
        + [
            OntologyPropertyFacetSummary(
                project_id=project.id,
                property_name="untouched",
                value_type="string",
                policy_scope=scope,
                complete=True,
                dirty=False,
                count=0,
            )
            for scope in ("public", "sensitive")
        ]
    )
    db_session.commit()

    entity = _add_entity(db_session, project, name="Edited", properties={})
    entity.properties = {"label": "gold"}
    db_session.add(entity)
    db_session.commit()
    sync_entity_property_values(db_session, entity)
    db_session.commit()
    db_session.expire_all()

    rows = {
        (row.property_name, row.policy_scope): row.dirty
        for row in db_session.exec(
            select(OntologyPropertyFacetSummary).where(
                col(OntologyPropertyFacetSummary.project_id) == project.id
            )
        ).all()
    }
    assert rows[("label", "public")] is True
    assert rows[("label", "sensitive")] is True
    assert rows[("untouched", "public")] is False
    assert rows[("untouched", "sensitive")] is False


def test_branch_entity_property_write_does_not_mark_the_cache_dirty(
    db_session: Session, project: Project
) -> None:
    """A branch's writes are invisible to this Main-only cache, so they
    must not mark it dirty -- that would force a rescan for nothing the
    cache will ever reflect."""

    from backend.modules.ontology.property_values.service import sync_entity_property_values

    branch = ProjectBranch(project_id=project.id, name="a-branch", created_by=None)
    db_session.add(branch)
    db_session.commit()

    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id, project_id=project.id, name="label", value_type="string"
        )
    )
    db_session.add(
        OntologyPropertyFacetSummary(
            project_id=project.id,
            property_name="label",
            value_type="string",
            policy_scope="public",
            complete=True,
            dirty=False,
            count=0,
        )
    )
    db_session.commit()

    with selected_branch_scope(branch.id):
        entity = _add_entity(db_session, project, name="Branch entity", properties={})
        entity.project_branch_id = branch.id
        entity.properties = {"label": "gold"}
        db_session.add(entity)
        db_session.commit()
        sync_entity_property_values(db_session, entity)
        db_session.commit()
    db_session.expire_all()

    row = db_session.exec(
        select(OntologyPropertyFacetSummary).where(
            col(OntologyPropertyFacetSummary.project_id) == project.id,
            col(OntologyPropertyFacetSummary.policy_scope) == "public",
            col(OntologyPropertyFacetSummary.property_name) == "label",
        )
    ).one()
    assert row.dirty is False


def test_dirty_mark_during_first_ever_accumulation_rejects_the_publish(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A dirty-mark landing during a property's FIRST-EVER accumulation
    (no existing row yet) must not let that accumulation publish.

    Marking is an UPDATE: a no-op against a property with no row yet, so
    without inserting a placeholder row before accumulating anything, a
    write landing during the very first accumulation would have nothing
    to bump, and the refresh would insert the pre-write result as clean.
    """

    import backend.modules.ontology.property_values.facet_summary as facet_summary_module

    monkeypatch.setattr(facet_summary_module, "CHUNK_ROWS", 3)

    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id, project_id=project.id, name="score", value_type="number"
        )
    )
    db_session.commit()
    for index, value in enumerate(range(1, 4)):  # 3 entities: one chunk
        _add_entity(db_session, project, name=f"Scored {index}", properties={"score": str(value)})
    db_session.commit()

    # 3 entities, CHUNK_ROWS=3: the whole property fits in ONE chunk, so
    # _refresh_one_property never calls _persist_progress -- it goes
    # straight from the placeholder insert to _publish. Hooking _publish
    # (not _insert_placeholder_row) is what lands the concurrent write
    # AFTER captured_generation is actually read: _insert_placeholder_row
    # is followed immediately by session.commit(), which (SQLAlchemy's
    # default expire-on-commit) means existing_row.dirty_generation is
    # read fresh from the DB right after -- a write injected inside
    # _insert_placeholder_row lands BEFORE that commit and is folded into
    # the SAME commit, so captured_generation would already reflect the
    # bumped value and the race this test wants never happens.
    real_publish = facet_summary_module._publish
    concurrent_write_done = {"done": False}

    def _publish_with_concurrent_write(session, **kwargs):
        if not concurrent_write_done["done"]:
            # Right after captured_generation is fixed but before the
            # publish write: a materialization completes, writing a new
            # entity's score AND marking the property dirty -- exactly
            # what a real property-index completion hook does.
            concurrent_write_done["done"] = True
            _add_entity(session, project, name="Scored late", properties={"score": "999"})
            from backend.modules.ontology.property_values.facet_summary import (
                mark_project_properties_facet_summary_dirty,
            )

            mark_project_properties_facet_summary_dirty(session, kwargs["project_id"], ["score"])
            session.commit()
        return real_publish(session, **kwargs)

    monkeypatch.setattr(facet_summary_module, "_publish", _publish_with_concurrent_write)

    report = refresh_project_facet_summary(db_session, project.id, pacer=_unpaced())
    db_session.commit()
    assert "sensitive:score (generation changed)" in report.in_progress_properties

    row_after_first = db_session.exec(
        select(OntologyPropertyFacetSummary).where(
            col(OntologyPropertyFacetSummary.project_id) == project.id,
            col(OntologyPropertyFacetSummary.policy_scope) == "sensitive",
            col(OntologyPropertyFacetSummary.property_name) == "score",
        )
    ).one()
    assert row_after_first.dirty is True
    assert row_after_first.complete is False  # never published a stale value

    monkeypatch.setattr(facet_summary_module, "_publish", real_publish)
    passes = 0
    for _ in range(10):
        report = refresh_project_facet_summary(db_session, project.id, pacer=_unpaced())
        db_session.commit()
        passes += 1
        if report.in_progress == 0:
            break

    live = project_property_facets(
        db_session,
        project.id,
        use_cache=False,
    )
    live_score = {r["key"]: r for r in live["filterable_properties"]}["score"]
    assert live_score["count"] == 4  # 3 initial + 1 late-added

    row = db_session.exec(
        select(OntologyPropertyFacetSummary).where(
            col(OntologyPropertyFacetSummary.project_id) == project.id,
            col(OntologyPropertyFacetSummary.policy_scope) == "sensitive",
            col(OntologyPropertyFacetSummary.property_name) == "score",
        )
    ).one()
    assert row.complete is True
    assert row.count == 4 == live_score["count"]


def test_concurrent_writers_with_overlapping_properties_do_not_deadlock(engine) -> None:
    """Two writer transactions touching overlapping properties in opposite
    order complete without deadlocking, and both after-commit marks land.

    Uses two REAL, independent connections/threads (not the savepoint
    -shared ``db_session`` fixture, which can only ever have one active
    transaction and so cannot exercise real concurrency): the scenario the
    round-7 review flagged -- marking the shared per-(project, property)
    summary rows inside the writer's own transaction would hold their row
    locks until commit, risking deadlock between two writers marking
    overlapping properties in different orders. The after-commit
    scheduling (facet_summary_dirty_after_commit) means neither writer's
    own transaction ever touches those rows at all.
    """

    import threading
    import uuid

    from sqlalchemy import text
    from sqlmodel import Session as RealSession

    from backend.modules.ontology.property_values.service import sync_entity_property_values

    project_id = uuid.uuid4()
    tenant_id = uuid.UUID("00000000-0000-4000-8000-000000000001")
    owner_id = uuid.uuid4()

    # Everyone here writes as the project owner; a thread starts without an identity.
    with acting_as(owner_id, tenant_id):
        setup = RealSession(engine)
        try:
            setup.execute(
                text(
                    "INSERT INTO users (id, email, display_name, is_active, is_admin, "
                    "created_at, updated_at, force_password_change) VALUES "
                    "(:id, :email, 'Deadlock Test Owner', true, false, now(), now(), false)"
                ),
                {"id": owner_id, "email": f"deadlock-{owner_id}@example.com"},
            )
            setup.execute(
                text(
                    "INSERT INTO projects (id, name, description, owner_id, created_at, "
                    "updated_at, tenant_id, ferpa_protected) VALUES "
                    "(:id, 'Deadlock test project', '', :owner_id, now(), now(), "
                    ":tenant_id, false)"
                ),
                {"id": project_id, "owner_id": owner_id, "tenant_id": tenant_id},
            )
            setup.add(
                OntologyPropertyDefinition(
                    tenant_id=tenant_id, project_id=project_id, name="p1", value_type="string"
                )
            )
            setup.add(
                OntologyPropertyDefinition(
                    tenant_id=tenant_id, project_id=project_id, name="p2", value_type="string"
                )
            )
            # Pre-existing, already-complete rows for both properties, so the
            # after-commit marks have real rows to flip -- otherwise marking a
            # never-refreshed property is a no-op and "both marks land" would
            # not be meaningfully checkable.
            for name in ("p1", "p2"):
                setup.add(
                    OntologyPropertyFacetSummary(
                        project_id=project_id,
                        property_name=name,
                        value_type="string",
                        policy_scope="public",
                        complete=True,
                        dirty=False,
                        count=0,
                    )
                )
            entity_a = Entity(
                tenant_id=tenant_id,
                project_id=project_id,
                entity_type="thing",
                canonical_name="A",
                properties={},
            )
            entity_b = Entity(
                tenant_id=tenant_id,
                project_id=project_id,
                entity_type="thing",
                canonical_name="B",
                properties={},
            )
            setup.add(entity_a)
            setup.add(entity_b)
            setup.commit()
            entity_a_id, entity_b_id = entity_a.id, entity_b.id
        finally:
            setup.close()

        errors: list[BaseException] = []
        start_barrier = threading.Barrier(2)

        def _writer(entity_id: uuid_module.UUID, properties: dict) -> None:
            session = RealSession(engine)
            try:
                with acting_as(owner_id, tenant_id):
                    entity = session.get(Entity, entity_id)
                    entity.properties = properties
                    session.add(entity)
                    start_barrier.wait(timeout=5)
                    sync_entity_property_values(session, entity)
                    session.commit()
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)
            finally:
                session.close()

        thread_a = threading.Thread(target=_writer, args=(entity_a_id, {"p1": "a1", "p2": "a2"}))
        thread_b = threading.Thread(target=_writer, args=(entity_b_id, {"p2": "b2", "p1": "b1"}))
        thread_a.start()
        thread_b.start()
        thread_a.join(timeout=30)
        thread_b.join(timeout=30)

        try:
            assert not errors, f"writer transaction(s) failed: {errors}"

            check = RealSession(engine)
            try:
                rows = {
                    row.property_name: row.dirty
                    for row in check.exec(
                        select(OntologyPropertyFacetSummary).where(
                            col(OntologyPropertyFacetSummary.project_id) == project_id
                        )
                    ).all()
                }
                assert rows == {"p1": True, "p2": True}
            finally:
                check.close()
        finally:
            cleanup = RealSession(engine)
            try:
                cleanup.execute(
                    text("DELETE FROM ontology_property_values WHERE project_id = :p"),
                    {"p": project_id},
                )
                cleanup.execute(
                    text("DELETE FROM entities WHERE project_id = :p"), {"p": project_id}
                )
                cleanup.execute(
                    text("DELETE FROM ontology_property_definitions WHERE project_id = :p"),
                    {"p": project_id},
                )
                cleanup.execute(
                    text("DELETE FROM ontology_property_facet_summary WHERE project_id = :p"),
                    {"p": project_id},
                )
                cleanup.execute(text("DELETE FROM projects WHERE id = :p"), {"p": project_id})
                cleanup.execute(text("DELETE FROM users WHERE id = :o"), {"o": owner_id})
                cleanup.commit()
            finally:
                cleanup.close()


def test_dirty_mark_skips_a_row_that_is_dirty_and_not_accumulating(
    db_session: Session, project: Project
) -> None:
    """A row that is dirty and genuinely idle (``accumulating_generation``
    is NULL) costs a dirty-mark nothing: the WHERE excludes it entirely,
    so no row lock is taken and ``dirty_generation`` is left unchanged --
    not just an unchanged value written back, but no write at all.
    """

    from backend.modules.ontology.property_values.facet_summary import (
        mark_project_properties_facet_summary_dirty,
    )

    row = OntologyPropertyFacetSummary(
        project_id=project.id,
        property_name="score",
        value_type="number",
        policy_scope="public",
        complete=True,
        dirty=True,
        dirty_generation=3,
        accumulating_generation=None,
        count=5,
    )
    db_session.add(row)
    db_session.commit()

    marked = mark_project_properties_facet_summary_dirty(db_session, project.id, ["score"])
    db_session.commit()
    db_session.expire_all()

    assert marked == 0  # the WHERE excluded the row -- no update attempted
    refreshed = db_session.get(OntologyPropertyFacetSummary, row.id)
    assert refreshed is not None
    assert refreshed.dirty_generation == 3  # unchanged
    assert refreshed.dirty is True


def test_dirty_mark_always_bumps_a_row_that_is_accumulating(
    db_session: Session, project: Project
) -> None:
    """A row that is dirty AND accumulating (a pass is actively working on
    it right now, or was left mid-accumulation by a crashed process -- the
    two are indistinguishable from this table alone) is always bumped:
    skipping either would risk the stale-publish bug the generation
    mechanism exists to prevent.
    """

    from backend.modules.ontology.property_values.facet_summary import (
        mark_project_properties_facet_summary_dirty,
    )

    row = OntologyPropertyFacetSummary(
        project_id=project.id,
        property_name="score",
        value_type="number",
        policy_scope="public",
        complete=False,
        dirty=True,
        dirty_generation=3,
        accumulating_generation=3,
        progress_cursor='{"key": "1", "id": "00000000-0000-0000-0000-000000000000"}',
        count=0,
    )
    db_session.add(row)
    db_session.commit()

    marked = mark_project_properties_facet_summary_dirty(db_session, project.id, ["score"])
    db_session.commit()
    db_session.expire_all()

    assert marked == 1
    refreshed = db_session.get(OntologyPropertyFacetSummary, row.id)
    assert refreshed is not None
    assert refreshed.dirty_generation == 4  # bumped
    assert refreshed.accumulating_generation is None  # cleared
    assert refreshed.progress_cursor is None  # cleared -- discards the stale accumulator


def test_write_between_passes_of_a_multipass_property_is_not_lost(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A property big enough to need multiple passes yields after pass 1
    with ``progress_cursor`` set and ``accumulating_generation`` cleared
    (nothing is accumulating it between dispatched passes). A write
    landing in that gap must still be able to mark it: the mark bumps
    ``dirty_generation`` and resets ``progress_cursor`` even though the
    row is "dirty and not accumulating" -- the previous round's
    ``_NEEDS_MARK`` would have wrongly skipped this because it only
    checked ``accumulating_generation``, not ``progress_cursor``.

    A subsequent pass then restarts clean (not resuming into the stale,
    pre-write cursor) and the property eventually publishes the correct
    post-write value, not a mix.
    """

    import backend.modules.ontology.property_values.facet_summary as facet_summary_module
    from backend.modules.ontology.property_values.facet_summary import (
        mark_project_properties_facet_summary_dirty,
    )

    monkeypatch.setattr(facet_summary_module, "CHUNK_ROWS", 3)

    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id, project_id=project.id, name="score", value_type="number"
        )
    )
    db_session.commit()
    for index, value in enumerate(range(1, 13)):  # 12 entities, 3/chunk => 4 chunks
        _add_entity(db_session, project, name=f"Scored {index}", properties={"score": str(value)})
    db_session.commit()

    def _row(policy_scope: str) -> OntologyPropertyFacetSummary:
        return db_session.exec(
            select(OntologyPropertyFacetSummary).where(
                col(OntologyPropertyFacetSummary.project_id) == project.id,
                col(OntologyPropertyFacetSummary.policy_scope) == policy_scope,
                col(OntologyPropertyFacetSummary.property_name) == "score",
            )
        ).one()

    # Pass 1: exactly one chunk, well short of the 4 needed -- yields.
    pass1 = refresh_project_facet_summary(
        db_session, project.id, pacer=_unpaced(), max_chunks_per_property=1
    )
    db_session.commit()
    assert pass1.refreshed == 0
    assert pass1.in_progress >= 1

    row_after_pass1 = _row("sensitive")
    generation_after_pass1 = row_after_pass1.dirty_generation
    assert row_after_pass1.dirty is True
    assert row_after_pass1.accumulating_generation is None  # nothing accumulating it now
    assert row_after_pass1.progress_cursor is not None  # but real progress is saved

    # A write lands in the gap between passes: a new entity's raw typed
    # row (bypassing sync_entity_property_values's own auto-scheduled
    # mark, so the explicit mark below -- a real property-index
    # completion hook's call -- is the only thing under test here) and
    # the mark that hook issues.
    late_entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="school",
        canonical_name="Scored late",
        properties={"score": "999"},
    )
    db_session.add(late_entity)
    db_session.commit()
    db_session.add(
        OntologyPropertyValue(
            tenant_id=project.tenant_id,
            project_id=project.id,
            target_kind="entity",
            entity_id=late_entity.id,
            property_name="score",
            value_type="number",
            raw_text="999",
            value_number=999,
        )
    )
    db_session.commit()
    marked = mark_project_properties_facet_summary_dirty(db_session, project.id, ["score"])
    db_session.commit()

    assert marked >= 1  # NOT skipped, despite "dirty and not accumulating"
    row_after_mark = _row("sensitive")
    assert row_after_mark.dirty_generation == generation_after_pass1 + 1
    assert row_after_mark.progress_cursor is None  # reset -- discards the stale accumulator

    # Drive it to completion; however many passes that takes.
    passes = 1
    while True:
        report = refresh_project_facet_summary(
            db_session, project.id, pacer=_unpaced(), max_chunks_per_property=1
        )
        db_session.commit()
        passes += 1
        if report.in_progress == 0:
            break
        assert passes < 20  # sanity bound, not a real limit

    live = project_property_facets(
        db_session,
        project.id,
        use_cache=False,
    )
    live_score = {r["key"]: r for r in live["filterable_properties"]}["score"]
    assert live_score["count"] == 13  # 12 original + the late-added one

    final_row = _row("sensitive")
    assert final_row.complete is True
    assert final_row.dirty is False
    assert final_row.count == 13 == live_score["count"]
    assert float(final_row.max_number) == 999.0 == live_score["max"]


def test_whole_project_mark_between_passes_of_a_multipass_property_is_not_lost(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Same as the property-scoped case, but via the whole-project mark a
    merge issues (``mark_project_facet_summary_dirty``): it must also not
    skip a row that is dirty, not accumulating, but holding saved
    progress from a prior pass.
    """

    import backend.modules.ontology.property_values.facet_summary as facet_summary_module

    monkeypatch.setattr(facet_summary_module, "CHUNK_ROWS", 3)

    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id, project_id=project.id, name="score", value_type="number"
        )
    )
    db_session.commit()
    for index, value in enumerate(range(1, 13)):
        _add_entity(db_session, project, name=f"Scored {index}", properties={"score": str(value)})
    db_session.commit()

    def _row(policy_scope: str) -> OntologyPropertyFacetSummary:
        return db_session.exec(
            select(OntologyPropertyFacetSummary).where(
                col(OntologyPropertyFacetSummary.project_id) == project.id,
                col(OntologyPropertyFacetSummary.policy_scope) == policy_scope,
                col(OntologyPropertyFacetSummary.property_name) == "score",
            )
        ).one()

    pass1 = refresh_project_facet_summary(
        db_session, project.id, pacer=_unpaced(), max_chunks_per_property=1
    )
    db_session.commit()
    assert pass1.refreshed == 0
    assert pass1.in_progress >= 1

    row_after_pass1 = _row("sensitive")
    generation_after_pass1 = row_after_pass1.dirty_generation
    assert row_after_pass1.accumulating_generation is None
    assert row_after_pass1.progress_cursor is not None

    # A merge lands in the gap between passes: a new entity's raw typed
    # row (bypassing sync_entity_property_values's own auto-scheduled
    # mark, so the explicit whole-project mark below -- what a merge
    # issues -- is the only thing under test here) and the mark itself.
    late_entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="school",
        canonical_name="Scored late",
        properties={"score": "999"},
    )
    db_session.add(late_entity)
    db_session.commit()
    db_session.add(
        OntologyPropertyValue(
            tenant_id=project.tenant_id,
            project_id=project.id,
            target_kind="entity",
            entity_id=late_entity.id,
            property_name="score",
            value_type="number",
            raw_text="999",
            value_number=999,
        )
    )
    db_session.commit()
    marked = mark_project_facet_summary_dirty(db_session, project.id)
    db_session.commit()

    assert marked >= 1
    row_after_mark = _row("sensitive")
    assert row_after_mark.dirty_generation == generation_after_pass1 + 1
    assert row_after_mark.progress_cursor is None

    passes = 1
    while True:
        report = refresh_project_facet_summary(
            db_session, project.id, pacer=_unpaced(), max_chunks_per_property=1
        )
        db_session.commit()
        passes += 1
        if report.in_progress == 0:
            break
        assert passes < 20

    live = project_property_facets(
        db_session,
        project.id,
        use_cache=False,
    )
    live_score = {r["key"]: r for r in live["filterable_properties"]}["score"]
    assert live_score["count"] == 13

    final_row = _row("sensitive")
    assert final_row.complete is True
    assert final_row.dirty is False
    assert final_row.count == 13 == live_score["count"]
    assert float(final_row.max_number) == 999.0 == live_score["max"]
