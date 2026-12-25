"""Ground elevation as the placement pass writes it.

The pure sampling is covered next door in ``test_geo_ground_elevation``. What
this file covers is the one rule that only exists at the write boundary, and
that is invisible in the sampler's own tests:

A PASS THAT COULD NOT REACH THE TERRAIN SOURCE MUST NOT WRITE ITS IGNORANCE
OVER A KNOWN ELEVATION. Both "no elevation here" and "could not find out" are
None. The first is data and is written; the second is the absence of an answer
and must leave the stored value alone. Get that wrong and a five-minute outage
of the DEM host erases every elevation in the project -- and, because the
placement signature folds ``max(updated_at)``, re-runs the projection's whole
placement pass over the map it just made worse.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session, select

from backend.config import settings
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_geo_positions import EntityGeoPosition
from backend.models.projects.projects import Project
from backend.modules.ontology.geo.bindings import geo_binding_from_config
from backend.modules.ontology.geo.elevation import GroundElevationSampler, TerrainSource
from backend.modules.ontology.geo.writer import sync_geo_positions_for_entities
from backend.tests.support.geo_seed_helpers import LAT_LON_BINDING

pytestmark = pytest.mark.unit


class _Sampler(GroundElevationSampler):
    """A sampler with a fixed answer and a declared health, and no network."""

    def __init__(self, metres: float | None, *, degraded: bool = False, configured: bool = True):
        super().__init__(
            TerrainSource(
                template="https://terrain.example.com/{z}/{x}/{y}.png",
                encoding="terrarium",
                zoom=12,
            )
            if configured
            else None
        )
        self._metres = metres
        self._degraded = degraded

    def sample(self, lat: float | None, lon: float | None) -> float | None:
        if lat is None or lon is None:
            return None
        return self._metres


def _facility(session: Session, project: Project, *, name: str) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="facility",
        canonical_name=name,
        properties={"latitude": 39.7555, "longitude": -105.2211},
    )
    session.add(entity)
    session.flush()
    return entity


def _placement(session: Session, entity: Entity) -> EntityGeoPosition:
    return session.exec(
        select(EntityGeoPosition).where(EntityGeoPosition.entity_id == entity.id)
    ).one()


def _sync(session: Session, entity: Entity, sampler: GroundElevationSampler) -> int:
    return sync_geo_positions_for_entities(
        session,
        [entity],
        bindings_by_type={"facility": geo_binding_from_config(LAT_LON_BINDING)},
        sampler=sampler,
    )


def test_a_placed_entity_records_the_ground_under_it(db_session: Session, project: Project) -> None:
    entity = _facility(db_session, project, name="Golden")

    _sync(db_session, entity, _Sampler(1732.5))

    assert _placement(db_session, entity).ground_elevation_m == pytest.approx(1732.5)


def test_an_unconfigured_deployment_places_without_an_elevation(
    db_session: Session, project: Project
) -> None:
    """No terrain source is a legitimate deployment. The facility is placed and
    its elevation is NULL, which is what "unknown" looks like."""

    entity = _facility(db_session, project, name="Golden")

    _sync(db_session, entity, _Sampler(None, configured=False))

    placement = _placement(db_session, entity)
    assert placement.placement_status == "placed"
    assert placement.ground_elevation_m is None


def test_a_point_the_source_has_no_coverage_for_is_written_as_unknown(
    db_session: Session, project: Project
) -> None:
    """A healthy pass that finds no data has ANSWERED: this point has no known
    elevation, and NULL is how that is recorded. It is written, unlike the
    None that means the source could not be reached."""

    entity = _facility(db_session, project, name="Golden")
    _sync(db_session, entity, _Sampler(1732.5))

    _sync(db_session, entity, _Sampler(None))

    assert _placement(db_session, entity).ground_elevation_m is None


def test_a_degraded_pass_leaves_a_known_elevation_alone(
    db_session: Session, project: Project
) -> None:
    """THE RULE THIS FILE EXISTS FOR. The DEM host is unreachable, so this pass
    has no opinion about elevation -- and an opinion is exactly what writing
    NULL would record. The coordinates are still authoritative and still
    correct themselves; only the column nobody could sample is left as it was.
    """

    entity = _facility(db_session, project, name="Golden")
    _sync(db_session, entity, _Sampler(1732.5))

    written = _sync(db_session, entity, _Sampler(None, degraded=True))

    assert written == 0
    assert _placement(db_session, entity).ground_elevation_m == pytest.approx(1732.5)


def test_a_degraded_pass_still_corrects_the_coordinates(
    db_session: Session, project: Project
) -> None:
    """Refusing to write the elevation must not become refusing to write the
    placement. A facility whose latitude was corrected during a terrain outage
    still moves; it simply keeps the elevation it had until a healthy pass can
    sample the new point."""

    entity = _facility(db_session, project, name="Golden")
    _sync(db_session, entity, _Sampler(1732.5))

    entity.properties = {"latitude": 40.0150, "longitude": -105.2705}
    db_session.add(entity)
    db_session.flush()
    _sync(db_session, entity, _Sampler(None, degraded=True))

    placement = _placement(db_session, entity)
    assert placement.lat == pytest.approx(40.0150)
    # Stale for the new coordinates, and deliberately so: the alternative is
    # erasing a known height because a host was down for a minute. The next
    # healthy pass over these coordinates replaces it.
    assert placement.ground_elevation_m == pytest.approx(1732.5)


def test_a_new_row_written_during_an_outage_records_unknown(
    db_session: Session, project: Project
) -> None:
    """The degraded rule protects a value that EXISTS. A row being created has
    none, so NULL is not erasing anything -- it is the honest state of a
    facility nothing has sampled yet."""

    entity = _facility(db_session, project, name="Golden")

    _sync(db_session, entity, _Sampler(None, degraded=True))

    assert _placement(db_session, entity).ground_elevation_m is None


def test_a_changed_elevation_is_corrected(db_session: Session, project: Project) -> None:
    """A healthy pass is authoritative in both directions: it may lower a
    facility as well as raise one, which is what makes a corrected DEM source
    or a corrected coordinate reach the map."""

    entity = _facility(db_session, project, name="Golden")
    _sync(db_session, entity, _Sampler(1732.5))

    _sync(db_session, entity, _Sampler(1600.0))

    assert _placement(db_session, entity).ground_elevation_m == pytest.approx(1600.0)


def test_the_entity_write_path_never_reaches_the_terrain_source(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """THE DEFECT THIS PINS AGAINST. ``sync_entity_property_values`` runs on
    every entity create and every merge, so a sampler acquired by default here
    would put an external HTTP host inside the transaction of every ontology
    write -- a lock held across network I/O nobody here controls, on a path a
    175k-row merge walks, in a codebase that has already had a blocked write
    queue every reader behind it.

    So the default is no sampler at all, and the proof is that nothing reaches
    the network: not a fetch that fails softly, not a fetch at all. The
    elevation stays NULL until a bulk pass samples it, which is what NULL has
    always meant.
    """

    from backend.modules.ontology.geo import elevation as elevation_module

    def forbidden(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("the entity write path must not fetch a terrain tile")

    monkeypatch.setattr(elevation_module, "egress_fetch", forbidden)
    monkeypatch.setitem(
        settings.basemap_tile_templates, "TERRAIN", "https://terrain.example.com/{z}/{x}/{y}.png"
    )
    monkeypatch.setitem(settings.basemap_tile_encodings, "TERRAIN", "terrarium")
    monkeypatch.setitem(settings.basemap_tile_max_zooms, "TERRAIN", 12)
    entity = _facility(db_session, project, name="Golden")

    # No sampler argument: exactly how sync_entity_property_values calls it.
    sync_geo_positions_for_entities(
        db_session,
        [entity],
        bindings_by_type={"facility": geo_binding_from_config(LAT_LON_BINDING)},
    )

    placement = _placement(db_session, entity)
    assert placement.placement_status == "placed"
    assert placement.ground_elevation_m is None


def test_the_bulk_type_pass_fills_an_elevation_the_write_path_left_unknown(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """THE PATH THAT MAKES THE COLUMN REACH A MAP, and the one the ops backfill
    (``scripts/backfill_entity_geo_positions``) drives page by page.

    Because the entity-write path deliberately never samples, every facility
    created or edited between bulk passes carries NULL. That is only tolerable
    if the bulk pass actually FILLS those NULLs rather than skipping rows whose
    coordinates have not moved -- the upsert writes only when something
    differs, and the elevation going from unknown to a number is exactly such a
    difference. It matters more than it looks: the pane applies elevation only
    when every drawn mark has one, so a single unfilled row draws the whole
    viewport flat.
    """

    from backend.modules.ontology.geo.writer import place_entity_type_page

    entity = _facility(db_session, project, name="Golden")
    # As the entity-write path leaves it: placed, elevation unknown.
    _sync(db_session, entity, _Sampler(None, configured=False))
    assert _placement(db_session, entity).ground_elevation_m is None

    monkeypatch.setattr(
        "backend.modules.ontology.geo.writer.sampler_from_settings",
        lambda: _Sampler(1732.5),
    )
    page = place_entity_type_page(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="facility",
        binding=geo_binding_from_config(LAT_LON_BINDING),
    )

    assert page.placed == 1
    assert _placement(db_session, entity).ground_elevation_m == pytest.approx(1732.5)
