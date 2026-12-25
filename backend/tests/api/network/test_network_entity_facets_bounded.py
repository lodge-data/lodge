"""Statement-timeout degrade for the network projection's property facets.

Same treatment as ``project_property_facets``
(``backend.modules.ontology.property_values.facets``), applied here because
``projected_property_facets`` runs the same shape of aggregate over
``ontology_property_values`` (see backend/api/network/entity_facets.py).
"""

from __future__ import annotations

from contextlib import contextmanager

import pytest
from sqlalchemy.exc import OperationalError
from sqlmodel import Session

from backend.api.network.entity_facets import projected_property_facets
from backend.core.network.projections import materialize_network_graph_projection
from backend.models.projects.projects import Project
from backend.tests.api.ontology.test_ontology_entity_property_filters import _seed_schools

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _timeout_error() -> OperationalError:
    return OperationalError(
        "SELECT 1", {}, Exception("canceling statement due to statement timeout")
    )


@contextmanager
def _bounded_statement_always_times_out(_session, _timeout_ms):
    raise _timeout_error()
    yield  # pragma: no cover


def _nth_call_times_out(n: int):
    from backend.modules.project_branches.main_references import (
        bounded_statement as real_bounded_statement,
    )

    calls = {"i": 0}

    @contextmanager
    def fake(session, timeout_ms):
        calls["i"] += 1
        if calls["i"] == n:
            raise _timeout_error()
        with real_bounded_statement(session, timeout_ms):
            yield

    return fake


def _materialize(db_session: Session, project: Project):
    projection = materialize_network_graph_projection(
        db_session, project_id=project.id, tenant_id=project.tenant_id
    )
    db_session.commit()
    return projection


def test_key_discovery_timeout_returns_empty_partial_result_not_silent_empty(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_schools(db_session, project)
    projection = _materialize(db_session, project)
    monkeypatch.setattr(
        "backend.modules.project_branches.main_references.bounded_statement",
        _bounded_statement_always_times_out,
    )

    facets = projected_property_facets(
        db_session,
        projection=projection,
        entity_type=None,
    )

    assert list(facets) == []
    assert facets.partial is True


def test_value_counts_timeout_keeps_known_keys_pending_not_empty(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_schools(db_session, project)
    projection = _materialize(db_session, project)
    # First bounded_statement call is key discovery (succeeds); second is the
    # value-counts query for "multi" (string/enum/boolean) facets.
    monkeypatch.setattr(
        "backend.modules.project_branches.main_references.bounded_statement",
        _nth_call_times_out(2),
    )

    facets = projected_property_facets(
        db_session,
        projection=projection,
        entity_type=None,
    )

    assert facets.partial is True
    multi = [row for row in facets if row["kind"] == "multi"]
    assert multi  # "state" is a string property -> at least one multi facet
    for row in multi:
        assert row["pending"] is True
        assert row["values"] == []
    # Range/daterange facets from the first (successful) query are untouched.
    ranged = [row for row in facets if row["kind"] in ("range", "daterange")]
    assert ranged
    assert all("pending" not in row for row in ranged)


def test_no_timeout_returns_the_same_result_as_before(
    db_session: Session, project: Project
) -> None:
    _seed_schools(db_session, project)
    projection = _materialize(db_session, project)

    facets = projected_property_facets(
        db_session,
        projection=projection,
        entity_type=None,
    )

    assert facets.partial is False
    state = next(row for row in facets if row["key"] == "state")
    assert state["kind"] == "multi"
    assert {v["value"] for v in state["values"]} == {"WI", "IL"}
