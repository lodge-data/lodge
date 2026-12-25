"""The enqueue: what the write path asks for, and what the worker does with it.

The write path may not FETCH -- a lock held across network I/O on a path a
175k-row merge walks. It may still RECORD that a row needs an elevation, and it
already does: a placed row with a NULL ``ground_elevation_m`` is the queue. What
these tests pin is the difference between those two statements, because reading
the second out of the first is what produced the version of this feature that
only converged when somebody remembered to run a backfill.

Four properties, each of which fails silently rather than loudly:

* ONE message per project per transaction, however many rows moved;
* AFTER commit, never inside it;
* the fill writes through a path that bumps ``updated_at``, or the projection
  never re-materializes and the map stays flat over a correct sidecar;
* and with no terrain configured, nothing happens at all -- no message, no
  fetch, no cost on the default deployment.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, col, select

from backend.config import settings
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_geo_positions import EntityGeoPosition
from backend.models.projects.projects import Project
from backend.modules.ontology.geo import elevation as elevation_module
from backend.modules.ontology.geo import elevation_enqueue
from backend.modules.ontology.geo.bindings import geo_binding_from_config
from backend.modules.ontology.geo.elevation import GroundElevationSampler, TerrainSource
from backend.modules.ontology.geo.elevation_fill import fill_missing_ground_elevations
from backend.modules.ontology.geo.writer import sync_geo_positions_for_entities
from backend.tests.support.geo_seed_helpers import LAT_LON_BINDING

pytestmark = pytest.mark.unit

_TERRAIN_TEMPLATE = "https://terrain.example.com/{z}/{x}/{y}.png"


class _Sampler(GroundElevationSampler):
    """A sampler with a fixed answer and no network."""

    def __init__(self, metres: float | None = 1732.5, *, configured: bool = True) -> None:
        super().__init__(
            TerrainSource(template=_TERRAIN_TEMPLATE, encoding="terrarium", zoom=12)
            if configured
            else None
        )
        self._metres = metres

    def sample(self, lat: float | None, lon: float | None) -> float | None:
        return None if lat is None or lon is None else self._metres


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every message the enqueue would put on the broker."""

    messages: list[str] = []
    monkeypatch.setattr(
        elevation_enqueue, "_send", lambda project_id: messages.append(str(project_id))
    )
    return messages


@pytest.fixture
def terrain(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(settings.basemap_tile_templates, "TERRAIN", _TERRAIN_TEMPLATE)
    monkeypatch.setitem(settings.basemap_tile_encodings, "TERRAIN", "terrarium")
    monkeypatch.setitem(settings.basemap_tile_max_zooms, "TERRAIN", 12)


def _facilities(session: Session, project: Project, count: int) -> list[Entity]:
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="facility",
            canonical_name=f"Plant {index:03d}",
            properties={"latitude": 39.75 + index * 0.001, "longitude": -105.22},
        )
        for index in range(count)
    ]
    session.add_all(entities)
    session.flush()
    return entities


def _sync(session: Session, entities: list[Entity]) -> None:
    sync_geo_positions_for_entities(
        session,
        entities,
        bindings_by_type={"facility": geo_binding_from_config(LAT_LON_BINDING)},
    )


def _unfilled(session: Session, project: Project) -> int:
    return len(
        session.exec(
            select(EntityGeoPosition)
            .where(col(EntityGeoPosition.project_id) == project.id)
            .where(col(EntityGeoPosition.ground_elevation_m).is_(None))
            .where(col(EntityGeoPosition.placement_status) == "placed")
        ).all()
    )


# ---------------------------------------------------------------------------
# The enqueue
# ---------------------------------------------------------------------------


def test_a_batch_of_many_rows_enqueues_exactly_one_message(
    db_session: Session, project: Project, sent: list[str], terrain: None
) -> None:
    """THE COALESCING CONDITION, asserted on the COUNT rather than on "it
    worked". The write path reaches the enqueue once per placement batch and a
    merge can walk 100k rows; un-coalesced that is 100k messages describing one
    piece of work -- the storm the fetch ban existed to prevent, moved from the
    DEM host to the broker."""

    entities = _facilities(db_session, project, 25)

    _sync(db_session, entities)
    db_session.commit()

    assert sent == [str(project.id)]


def test_several_batches_in_one_transaction_still_enqueue_one_message(
    db_session: Session, project: Project, sent: list[str], terrain: None
) -> None:
    """A caller that syncs in chunks is the ordinary shape of a bulk write, and
    the message is about the PROJECT rather than about a batch."""

    first = _facilities(db_session, project, 5)
    second = _facilities(db_session, project, 5)

    _sync(db_session, first)
    _sync(db_session, second)
    db_session.commit()

    assert sent == [str(project.id)]


def test_nothing_is_enqueued_until_the_transaction_commits(
    db_session: Session, project: Project, sent: list[str], terrain: None
) -> None:
    """A message about a row that is not visible yet is a worker racing the
    transaction that produced it: it would open its own session, find nothing
    to fill, and return -- while the row it was sent for commits a millisecond
    later and waits for an edit that may never come."""

    entities = _facilities(db_session, project, 3)

    _sync(db_session, entities)

    assert sent == []
    db_session.commit()
    assert sent == [str(project.id)]


def test_a_rolled_back_transaction_enqueues_nothing(
    db_session: Session, project: Project, sent: list[str], terrain: None
) -> None:
    """Correct rather than merely tidy: the rows the message would have been
    about do not exist."""

    entities = _facilities(db_session, project, 3)
    _sync(db_session, entities)

    db_session.rollback()

    assert sent == []


def test_a_deployment_with_no_terrain_enqueues_nothing(
    db_session: Session, project: Project, sent: list[str]
) -> None:
    """The default deployment. A message whose only possible outcome is an
    early return is a message not worth sending."""

    entities = _facilities(db_session, project, 5)

    _sync(db_session, entities)
    db_session.commit()

    assert sent == []


def test_a_broker_that_refuses_does_not_fail_the_write(
    db_session: Session, project: Project, terrain: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The message is a hint. The placement is what the user asked for, and a
    Redis outage must not roll it back."""

    def refuse(project_id: uuid.UUID) -> None:
        raise RuntimeError("broker is down")

    monkeypatch.setattr(elevation_enqueue, "_send", refuse)
    entities = _facilities(db_session, project, 3)

    _sync(db_session, entities)
    db_session.commit()

    assert _unfilled(db_session, project) == 3


# ---------------------------------------------------------------------------
# The fill
# ---------------------------------------------------------------------------


def test_the_fill_writes_through_a_path_that_bumps_updated_at(
    db_session: Session, project: Project, terrain: None
) -> None:
    """THE SEAM CONDITION. network_geo_placement_signature folds
    max(updated_at) over these rows and the projection re-materializes geo_z
    only when that signature moves, so a bare UPDATE that set the column would
    fill the sidecar and leave a permanently flat map above it -- with both
    halves looking healthy from their own end."""

    entities = _facilities(db_session, project, 3)
    _sync(db_session, entities)
    db_session.commit()
    before = {
        row.id: row.updated_at
        for row in db_session.exec(
            select(EntityGeoPosition).where(col(EntityGeoPosition.project_id) == project.id)
        ).all()
    }

    filled = fill_missing_ground_elevations(
        db_session, project_id=project.id, sampler=_Sampler(1732.5)
    )
    db_session.commit()

    assert filled == 3
    rows = db_session.exec(
        select(EntityGeoPosition).where(col(EntityGeoPosition.project_id) == project.id)
    ).all()
    assert all(row.ground_elevation_m == pytest.approx(1732.5) for row in rows)
    assert all(row.updated_at > before[row.id] for row in rows)


def test_the_fill_touches_nothing_when_no_terrain_is_configured(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Proven the strict way: the fetch RAISES, so the assertion is that
    nothing reached the network rather than that a failure was swallowed."""

    def forbidden(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("an unconfigured deployment must not fetch a terrain tile")

    monkeypatch.setattr(elevation_module, "egress_fetch", forbidden)
    monkeypatch.delitem(settings.basemap_tile_templates, "TERRAIN", raising=False)
    entities = _facilities(db_session, project, 3)
    _sync(db_session, entities)
    db_session.commit()

    assert fill_missing_ground_elevations(db_session, project_id=project.id) == 0
    assert _unfilled(db_session, project) == 3


def test_a_degraded_source_stops_rather_than_recording_no_elevation(
    db_session: Session, project: Project, terrain: None
) -> None:
    """A source that stops answering partway through leaves the rest NULL,
    which is what NULL means and is what a later pass will pick up. Writing on
    regardless would record "no elevation here" for points nobody could ask
    about."""

    entities = _facilities(db_session, project, 4)
    _sync(db_session, entities)
    db_session.commit()
    sampler = _Sampler(None)
    sampler._degraded = True

    filled = fill_missing_ground_elevations(db_session, project_id=project.id, sampler=sampler)
    db_session.commit()

    assert filled == 0
    assert _unfilled(db_session, project) == 4


def test_a_second_pass_has_nothing_left_to_do(
    db_session: Session, project: Project, terrain: None
) -> None:
    """The queue is the data, so it empties itself. A fill that kept finding
    the same rows would re-sample the whole project on every write."""

    entities = _facilities(db_session, project, 3)
    _sync(db_session, entities)
    db_session.commit()
    fill_missing_ground_elevations(db_session, project_id=project.id, sampler=_Sampler(1732.5))
    db_session.commit()

    assert (
        fill_missing_ground_elevations(db_session, project_id=project.id, sampler=_Sampler(1732.5))
        == 0
    )


# ---------------------------------------------------------------------------
# The actor
# ---------------------------------------------------------------------------


def test_the_actor_fills_and_the_projection_can_see_it(
    db_session: Session,
    project: Project,
    terrain: None,
    session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The actor end to end, through the path that bumps ``updated_at``.

    Asserting the timestamps moved rather than only that the column is set,
    because that is the difference between a fill the map picks up and a fill
    that sits under a permanently flat pane. The signature that gates
    re-materialization folds ``max(updated_at)`` over exactly these rows.
    """

    from backend.workers import geo_elevation as worker

    entities = _facilities(db_session, project, 3)
    _sync(db_session, entities)
    db_session.commit()
    before = max(
        row.updated_at
        for row in db_session.exec(
            select(EntityGeoPosition).where(col(EntityGeoPosition.project_id) == project.id)
        ).all()
    )
    monkeypatch.setattr(worker, "sampler_from_settings", lambda: _Sampler(1732.5))
    # The actor opens its own session, as it does in the worker process.
    monkeypatch.setattr(worker.runtime, "get_session", session_factory)

    # The actor's body, not the message: dramatiq's own dispatch is not what is
    # under test and a broker in a unit test would be testing dramatiq.
    worker.fill_ground_elevations.fn(str(project.id))

    db_session.expire_all()
    rows = db_session.exec(
        select(EntityGeoPosition).where(col(EntityGeoPosition.project_id) == project.id)
    ).all()
    assert all(row.ground_elevation_m == pytest.approx(1732.5) for row in rows)
    assert max(row.updated_at for row in rows) > before


def test_the_actor_never_reaches_the_network_without_terrain(
    db_session: Session,
    project: Project,
    session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """THE NO-OP CONDITION, proven the strict way. The fetch RAISES, so this
    asserts nothing was attempted rather than that a failure was tolerated. No
    terrain configured is the default deployment and no tile may be requested
    for it.

    The actor does still open a session, and that is not the sampling half: a
    geographic read above the inline cap enqueues this same message for a
    projection whose PLACEMENT is stale, which is true whether or not any
    terrain is configured. What must cost nothing without terrain is the
    fetching, and nothing here fetches.
    """

    from backend.workers import geo_elevation as worker

    def forbidden(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("an unconfigured deployment must not fetch a terrain tile")

    monkeypatch.setattr(elevation_module, "egress_fetch", forbidden)
    monkeypatch.delitem(settings.basemap_tile_templates, "TERRAIN", raising=False)
    monkeypatch.setattr(worker.runtime, "get_session", session_factory)
    entities = _facilities(db_session, project, 3)
    _sync(db_session, entities)
    db_session.commit()

    worker.fill_ground_elevations.fn(str(project.id))

    assert _unfilled(db_session, project) == 3


def test_the_actor_enters_its_broker_restored_branch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.core.ontology.branch_scope import (
        current_project_branch_id,
        selected_branch_scope,
    )
    from backend.workers import geo_elevation as worker

    project_id = uuid.uuid4()
    branch_id = uuid.uuid4()
    observed: list[tuple[uuid.UUID, str | None, uuid.UUID | None]] = []

    def observe(project: uuid.UUID, *, project_branch_id: str | None) -> None:
        observed.append((project, project_branch_id, current_project_branch_id()))

    monkeypatch.setattr(worker, "_fill_ground_elevations", observe)
    with selected_branch_scope(branch_id):
        worker.fill_ground_elevations.fn(str(project_id), str(branch_id))

    assert observed == [(project_id, str(branch_id), branch_id)]


def test_the_actor_rejects_a_route_that_disagrees_with_the_broker_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.workers import geo_elevation as worker

    called = False

    def observe(*_args: object, **_kwargs: object) -> None:
        nonlocal called
        called = True

    monkeypatch.setattr(worker, "_fill_ground_elevations", observe)
    with selected_branch_scope(uuid.uuid4()):
        worker.fill_ground_elevations.fn(str(uuid.uuid4()), str(uuid.uuid4()))

    assert not called


def test_the_actor_rides_an_existing_queue(monkeypatch: pytest.MonkeyPatch) -> None:
    """A queue name no deployment lists is silently orphaned wherever
    LODGE_WORKER_QUEUES is pinned, and an orphaned queue presents as "the
    feature just never runs" -- the exact silence this feature exists to
    remove. Pinned as a test because the failure is invisible in every
    environment that does not pin its queues, including this one."""

    from backend.workers import geo_elevation as worker

    assert worker.fill_ground_elevations.queue_name == "background"


def test_the_actor_module_is_in_the_worker_bootstrap() -> None:
    """A registration NO GATE EXECUTES, which is why it is asserted statically.

    ``backend/workers/__init__`` imports each actor module for its side effect:
    that is what registers the actor with the broker in a worker process.
    Nothing else runs that list -- every worker test imports its own module
    directly, as the tests above do -- so leaving this feature out of it would
    pass tsc's equivalent, pytest, ruff and the build, while ``.send()`` kept
    succeeding (dramatiq encodes an actor name and a queue, and neither needs
    the actor to exist here) and the messages piled up with no consumer.

    That is the same shape as a queue nobody lists and a comment nobody wrote:
    present, plausible, and unobserved by anything that runs. Parsed rather
    than imported because importing the package configures a Redis broker, and
    a test that needs a broker to prove a list contains a string is a test that
    fails for reasons unrelated to what it asks.
    """

    import ast
    from pathlib import Path

    source = Path("backend/workers/__init__.py").read_text()
    modules = {
        node.value
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }

    assert "backend.workers.geo_elevation" in modules


def test_requests_across_transactions_queue_one_fill_per_project(
    redis_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fills of one project must not run at once, each re-placing every
    node. Every request after the first is answered by the queued one."""

    from backend.workers import geo_elevation

    sends: list[str] = []
    monkeypatch.setattr(
        geo_elevation.fill_ground_elevations, "send", lambda *args: sends.append(args[0])
    )
    project_id, other = uuid.uuid4(), uuid.uuid4()

    for _ in range(5):
        elevation_enqueue._send(project_id)
        elevation_enqueue.enqueue_project_geo_refresh(project_id)
    elevation_enqueue._send(other)

    assert sends == [str(project_id), str(other)]


def test_a_fill_releases_the_queue_so_a_write_during_it_queues_one_follow_up(
    redis_client,
) -> None:
    project_id = uuid.uuid4()
    assert elevation_enqueue.claim_fill_queue(project_id, None)

    with elevation_enqueue.fill_slot(project_id, None) as turn:
        assert turn == "run"
        assert elevation_enqueue.claim_fill_queue(project_id, None)
        assert not elevation_enqueue.claim_fill_queue(project_id, None)

    assert redis_client.keys("lodge:ground-elevation-fill:running:*") == []


def test_a_fill_that_finds_another_running_waits_once_and_duplicates_are_dropped(
    redis_client,
) -> None:
    project_id = uuid.uuid4()

    with elevation_enqueue.fill_slot(project_id, None) as first:
        assert first == "run"
        with elevation_enqueue.fill_slot(project_id, None) as second:
            assert second == "wait"
        with elevation_enqueue.fill_slot(project_id, None) as third:
            assert third == "covered"


def test_a_busy_actor_message_is_sent_again_later_not_run_alongside(
    redis_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.workers import geo_elevation

    resent: list[dict] = []
    ran: list[uuid.UUID] = []
    monkeypatch.setattr(
        geo_elevation.fill_ground_elevations,
        "send_with_options",
        lambda **options: resent.append(options),
    )
    monkeypatch.setattr(
        geo_elevation, "_fill_ground_elevations", lambda project, **_: ran.append(project)
    )
    project_id = uuid.uuid4()

    with elevation_enqueue.fill_slot(project_id, None):
        geo_elevation.fill_ground_elevations.fn(str(project_id))
        geo_elevation.fill_ground_elevations.fn(str(project_id))
    geo_elevation.fill_ground_elevations.fn(str(project_id))

    assert ran == [project_id]
    assert [options["delay"] for options in resent] == [geo_elevation.FILL_BUSY_RETRY_MS]
