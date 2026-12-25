"""A placement is only real if the binding that produced it is visible.

``api/network/geo`` answers two questions at the READER's branch: which
entities are inside a drawn region, and why is a facility not on the map.
Both read ``entity_geo_positions``
through a branch overlay that admits Main's rows, because a branch working copy
is built from Main entities.

That overlay alone is not the whole rule. Unbinding a type inside a branch can
delete only the BRANCH's own placement rows; Main's rows, written while Main
still had the binding, survive by design. Without a binding-visibility test
those Main rows come straight back and both surfaces keep answering with
facilities the branch has taken off its map -- while the projection's own
placement pass, which does apply the test, has already retracted their
coordinates. One pane, two answers.

These tests exercise the SQL directly rather than through the HTTP client
because a request does not carry a checked-out branch: branch scope is a
contextvar that the agent's checkout pins in process, so ``project_branch_scope``
is how a branch reader is reproduced here.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.api.network.geo import (
    _bound_types_sql,
    _placement_report,
    _placement_status_counts,
)
from backend.core.ontology.branch_scope import (
    branch_scope_sql_params,
    project_branch_scope,
)
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.geo.containment import region_candidates
from backend.tests.support.geo_seed_helpers import (
    LAT_LON_BINDING,
    bind_facility_type,
    place_facility,
)

pytestmark = pytest.mark.unit

_HUNTSVILLE = (-86.58, 34.73)
_BOX = {"min_lon": -87.0, "min_lat": 34.0, "max_lon": -86.0, "max_lat": 35.0}
_SQUARE = "POLYGON ((-86.6 34.7, -86.5 34.7, -86.5 34.8, -86.6 34.8, -86.6 34.7))"


def _bind(
    session: Session,
    project: Project,
    *,
    project_branch_id: uuid.UUID | None = None,
    geo_binding: dict[str, Any] | None = None,
) -> None:
    bind_facility_type(
        session,
        project,
        project_branch_id=project_branch_id,
        geo_binding=geo_binding,
    )


def _placed_facility(session: Session, project: Project) -> Entity:
    lon, lat = _HUNTSVILLE
    # Main's row, carrying geometry: the region probe is one of the
    # surfaces a branch's binding edit has to reach.
    return place_facility(
        session,
        project,
        "Huntsville Plant",
        lon=lon,
        lat=lat,
        geometry_wkt=_SQUARE,
    )


def _branch(session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"branch-{uuid.uuid4().hex[:8]}",
    )
    session.add(branch)
    session.flush()
    return branch


@pytest.fixture
def bound_project(db_session: Session, project: Project) -> Entity:
    """Main declares the binding and holds the only placement row."""

    _bind(db_session, project)
    return _placed_facility(db_session, project)


def _params(project: Project) -> dict[str, Any]:
    return {
        "project_id": project.id,
        "tenant_id": project.tenant_id,
        "min_mention_count": 0,
        "candidate_limit": 100,
        **_BOX,
        **branch_scope_sql_params(),
    }


def _region_ids(session: Session, project: Project) -> list[uuid.UUID]:
    # The branch overlay is what is under test here; record access is pinned in
    # ``tests/integration/test_ontology_relationship_reads_access``.
    rows = region_candidates(session, _params(project), entity_type_filter=False)
    return [row["entity_id"] for row in rows]


def _report_counts(session: Session, project: Project) -> dict[str, int]:
    counts: dict[str, int] = {}
    params = {**_params(project), "refused_entity_ids": []}
    for (entity_type, _status, _reason), count in _placement_status_counts(
        session, params
    ).items():
        counts[entity_type] = counts.get(entity_type, 0) + count
    return counts


def _registry_bindings(session: Session, project: Project) -> dict[str, Any]:
    rows = session.execute(text(_bound_types_sql()), _params(project)).mappings()
    return {str(row["name"]): row["geo_binding"] for row in rows}


def test_main_sees_its_own_bound_placement(
    db_session: Session,
    project: Project,
    bound_project: Entity,
) -> None:
    """The control. Every exclusion below has to be the binding, not the setup."""

    assert _region_ids(db_session, project) == [bound_project.id]
    assert _report_counts(db_session, project) == {"facility": 1}
    assert _registry_bindings(db_session, project) == {"facility": LAT_LON_BINDING}


def test_a_branch_that_unbinds_a_type_gets_no_region_hit(
    db_session: Session,
    project: Project,
    bound_project: Entity,
) -> None:
    """An id returned here asserts a facility sits inside the drawn ring.

    The branch cleared the binding, so on its map nothing sits anywhere; the
    ring must come back empty rather than reporting Main's surviving row.
    """

    branch = _branch(db_session, project)
    with project_branch_scope(branch.id):
        _bind(db_session, project, project_branch_id=branch.id, geo_binding={})
        assert _region_ids(db_session, project) == []

    # And Main, which still declares the binding, is untouched by the branch's
    # edit: the exclusion is the reader's scope, not a deletion.
    assert _region_ids(db_session, project) == [bound_project.id]


def test_a_branch_that_unbinds_a_type_reports_nothing_placed(
    db_session: Session,
    project: Project,
    bound_project: Entity,
) -> None:
    """The report answers "why is this facility not on the map".

    Counting Main's surviving row here would answer "it IS on the map" to a
    branch whose map does not draw it, which is the one answer the report
    exists to make impossible.
    """

    branch = _branch(db_session, project)
    with project_branch_scope(branch.id):
        _bind(db_session, project, project_branch_id=branch.id, geo_binding={})
        assert _report_counts(db_session, project) == {}
        # The type is still in the registry for this branch; what it reports is
        # that it declares no binding, which is what makes the zero legible.
        assert _registry_bindings(db_session, project) == {"facility": {}}

    assert _report_counts(db_session, project) == {"facility": 1}


def test_the_assembled_report_names_every_registry_type_either_way(
    db_session: Session,
    project: Project,
    bound_project: Entity,
) -> None:
    """The report joins two queries over one registry, so it must never fail to
    find a home for a counted row.

    The count query and the per-type header both read the same ``bound_types``
    select, which is why the assembly can look an entry up directly. Pinned
    here because the alternative failure is a 500 on the surface an analyst
    opens precisely when the map already looks wrong.
    """

    main_report = _placement_report(db_session, project=project)
    assert main_report["by_type"]["facility"]["bound"] is True
    assert main_report["by_type"]["facility"]["placed"] == 1
    assert main_report["totals"]["placed"] == 1
    assert main_report["totals"]["bound_types"] == 1

    branch = _branch(db_session, project)
    with project_branch_scope(branch.id):
        _bind(db_session, project, project_branch_id=branch.id, geo_binding={})
        branch_report = _placement_report(db_session, project=project)

    # Still one entry for the type: it exists here, it is simply not on the map.
    assert branch_report["by_type"]["facility"]["bound"] is False
    assert branch_report["by_type"]["facility"]["placed"] == 0
    assert branch_report["totals"]["placed"] == 0
    assert branch_report["totals"]["unplaceable"] == 0
    assert branch_report["totals"]["bound_types"] == 0


def test_a_branch_that_keeps_the_binding_keeps_mains_placement(
    db_session: Session,
    project: Project,
    bound_project: Entity,
) -> None:
    """The join must not cost a branch the facilities it never touched.

    A branch inherits Main's type registry, so a branch that declares nothing of
    its own still sees the binding and still sees the placement. Without this,
    the fix for the unbind case would empty every branch's map instead.
    """

    branch = _branch(db_session, project)
    with project_branch_scope(branch.id):
        assert _region_ids(db_session, project) == [bound_project.id]
        assert _report_counts(db_session, project) == {"facility": 1}


def test_the_report_distinguishes_nothing_placed_yet_from_nothing_to_place(
    db_session: Session,
    project: Project,
    bound_project: Entity,
) -> None:
    """A bound type with entities and no placements must not read as empty.

    This is the whole backstop for deferred placement: a binding saved above
    the inline cap writes no placement rows until the caller finishes the
    resumable pass, and without an entity count that state is byte-identical to
    a bound type nobody has any entities for. One is an unfinished job someone
    has to go finish; the other is nothing at all. The report has to tell them
    apart or the deferred window is exactly the silent empty map the inline cap
    exists to prevent.
    """

    placed = _placement_report(db_session, project=project)
    assert placed["by_type"]["facility"]["entities"] == 1
    assert placed["by_type"]["facility"]["placed"] == 1
    assert placed["totals"]["entities"] == 1

    # Drop the placement row while leaving the binding and the entity: the
    # shape a deferred-and-abandoned pass leaves behind.
    db_session.execute(text("DELETE FROM entity_geo_positions"))
    db_session.flush()

    pending = _placement_report(db_session, project=project)
    assert pending["by_type"]["facility"]["bound"] is True
    assert pending["by_type"]["facility"]["entities"] == 1
    assert pending["by_type"]["facility"]["placed"] == 0
    assert pending["by_type"]["facility"]["missing"] == 0
    # Legible precisely because entities and placed disagree.
    assert pending["totals"]["entities"] == 1
    assert pending["totals"]["placed"] == 0
