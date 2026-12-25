"""A completed card knows the first instant one of its time windows turns over.

Each source of a ``now`` comparison in the brief reports when its answer can
next change: activity beside the entity, the second ring, linked and
name-scanned signals, and what is active nearby (counted hits as well as
listed ones). Nothing else lets an unchanged project's card go stale.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.ontology import create_type_definition
from backend.modules.ontology.entity_types.time_binding import TimeBinding
from backend.modules.ontology.geo.bindings import GeoBinding
from backend.modules.ontology.insights.brief_read import compute_entity_brief
from backend.modules.ontology.insights.entity_brief import (
    ACTIVE_OPEN_ENDED_DAYS,
    RECENT_DAYS,
    activity_thresholds,
    classify_activity,
)
from backend.modules.ontology.insights.freshness import ChangeHorizon
from backend.modules.ontology.insights.nearby import NEARBY_LIMIT, nearby_active
from backend.modules.ontology.insights.nearby_batch import nearby_active_batch
from backend.modules.ontology.relationship_types import create_relationship_type
from backend.tests.integration.ontology.test_entity_brief_window import _edge, _entity

pytestmark = pytest.mark.integration

NOW = datetime(2026, 9, 18, 23, 30, tzinfo=timezone.utc)


def _horizon(session: Session, project: Project, entity: Entity, **kwargs) -> datetime | None:
    changes = ChangeHorizon(NOW)
    compute_entity_brief(
        session,
        entity=entity,
        project=project,
        score_property=None,
        signal_days=7,
        now=NOW,
        changes=changes,
        **kwargs,
    )
    return changes.at


def test_horizon_keeps_the_earliest_instant_not_yet_passed() -> None:
    changes = ChangeHorizon(NOW)
    changes.note(None, NOW - timedelta(seconds=1), NOW + timedelta(days=3))
    changes.note(NOW + timedelta(days=1), NOW + timedelta(days=2))
    assert changes.at == NOW + timedelta(days=1)
    # A comparison made exactly at ``now`` can still flip a moment later.
    changes.note(NOW)
    assert changes.at == NOW


@pytest.mark.parametrize(
    "starts,ends",
    [
        (NOW - timedelta(days=1), NOW + timedelta(days=2)),
        (NOW - timedelta(days=40), NOW - timedelta(days=3)),
        (NOW - timedelta(days=3), None),
        (NOW + timedelta(days=2), None),
        (None, None),
    ],
)
def test_activity_holds_between_its_thresholds(
    starts: datetime | None, ends: datetime | None
) -> None:
    """Classification sampled hourly over two months never changes except at
    one of the reported thresholds."""

    thresholds = sorted(activity_thresholds(starts, ends))
    previous = classify_activity(starts, ends, now=NOW - timedelta(days=45))
    for hour in range(0, 24 * 90):
        instant = NOW - timedelta(days=45) + timedelta(hours=hour)
        state = classify_activity(starts, ends, now=instant)
        if state != previous:
            crossed = [t for t in thresholds if instant - timedelta(hours=1) <= t <= instant]
            assert crossed, (starts, ends, instant, previous, state)
        previous = state
    if ends is None and starts is not None:
        assert thresholds == [
            starts,
            starts + timedelta(days=ACTIVE_OPEN_ENDED_DAYS),
            starts + timedelta(days=RECENT_DAYS),
        ]


def _hazard_types(session: Session, project: Project) -> None:
    for name, props, time_binding in (
        ("commodity", [], None),
        ("route_chokepoint", [], None),
        (
            "natural_hazard",
            [
                {"name": "onset", "type": "date", "temporal": False},
                {"name": "expires", "type": "date", "temporal": False},
            ],
            {"valid_from_property": "onset", "valid_to_property": "expires"},
        ),
        (
            "news_item",
            [
                {"name": "headline", "type": "string", "temporal": False},
                {"name": "published_at", "type": "date", "temporal": False},
            ],
            {"valid_from_property": "published_at"},
        ),
    ):
        create_type_definition(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=name,
            display_name=name,
            properties=props,
            **({"time_binding": time_binding} if time_binding else {}),
        )
    for name, src, dst, policy in (
        ("chokepoint_carries_commodity", "route_chokepoint", "commodity", None),
        ("hazard_threatens_chokepoint", "natural_hazard", "route_chokepoint", None),
        (
            "news_mentions_route_chokepoint",
            "news_item",
            "route_chokepoint",
            {"mode": "text_mention", "text_property": "headline"},
        ),
    ):
        create_relationship_type(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=name,
            display_name=name,
            from_entity_type=src,
            to_entity_type=dst,
            cardinality="many_to_many",
            inference_enabled=policy is not None,
            inference_policy=policy,
        )


def test_activity_beside_the_entity_lapses_at_its_bound_end(
    db_session: Session, project: Project
) -> None:
    _hazard_types(db_session, project)
    strait = _entity(db_session, project, "route_chokepoint", "Strait")
    expires = NOW + timedelta(days=3)
    storm = _entity(
        db_session,
        project,
        "natural_hazard",
        "Storm",
        onset=(NOW - timedelta(days=1)).isoformat(),
        expires=expires.isoformat(),
    )
    _edge(db_session, project, storm, strait, "hazard_threatens_chokepoint")
    db_session.commit()
    assert _horizon(db_session, project, strait) == expires


def test_linked_coverage_lapses_when_its_oldest_counted_item_leaves_the_window(
    db_session: Session, project: Project
) -> None:
    _hazard_types(db_session, project)
    strait = _entity(db_session, project, "route_chokepoint", "Strait")
    for hours in (6, 30):
        headline = _entity(db_session, project, "news_item", f"Strait closes {hours}")
        headline.valid_from = NOW - timedelta(hours=hours)
        _edge(db_session, project, headline, strait, "news_mentions_route_chokepoint")
    db_session.commit()
    assert _horizon(db_session, project, strait) == NOW - timedelta(hours=30) + timedelta(days=7)


def test_the_second_ring_lapses_when_a_counted_neighbour_activity_ends(
    db_session: Session, project: Project
) -> None:
    _hazard_types(db_session, project)
    wheat = _entity(db_session, project, "commodity", "Wheat")
    strait = _entity(db_session, project, "route_chokepoint", "Strait")
    storm = _entity(db_session, project, "natural_hazard", "Storm")
    storm.valid_from, storm.valid_to = NOW - timedelta(days=1), NOW + timedelta(days=2)
    headline = _entity(db_session, project, "news_item", "Strait slows")
    headline.valid_from = NOW - timedelta(hours=6)
    _edge(db_session, project, strait, wheat, "chokepoint_carries_commodity")
    _edge(db_session, project, storm, strait, "hazard_threatens_chokepoint")
    _edge(db_session, project, headline, strait, "news_mentions_route_chokepoint")
    db_session.commit()
    # The storm leaves the strait's active count before the headline leaves
    # its coverage count; wheat's card shows both counts.
    assert _horizon(db_session, project, wheat) == NOW + timedelta(days=2)


def test_name_scanned_signals_lapse_as_the_oldest_candidate_ages_out(
    db_session: Session, project: Project
) -> None:
    create_type_definition(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="news_item",
        display_name="News",
        properties=[{"name": "published_at", "type": "date", "temporal": False}],
        time_binding={"valid_from_property": "published_at"},
    )
    harbour = _entity(db_session, project, "place", "Harbour")
    for days in (1, 2):
        news = _entity(
            db_session,
            project,
            "news_item",
            f"Harbour closed {days}",
            published_at=(NOW - timedelta(days=days)).isoformat(),
        )
        news.valid_from = NOW - timedelta(days=days)
    db_session.commit()
    assert _horizon(db_session, project, harbour) == NOW + timedelta(days=5)


def test_card_with_nothing_timed_holds_until_its_data_changes(
    db_session: Session, project: Project
) -> None:
    _hazard_types(db_session, project)
    wheat = _entity(db_session, project, "commodity", "Wheat")
    strait = _entity(db_session, project, "route_chokepoint", "Strait")
    _edge(db_session, project, strait, wheat, "chokepoint_carries_commodity")
    db_session.commit()
    assert _horizon(db_session, project, wheat, include_nearby=True) is None


def _require_postgis(session: Session) -> None:
    if not session.scalar(
        text("SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'postgis')")
    ):
        pytest.skip("Proximity windows require PostGIS")


def test_nearby_lapses_when_any_hit_within_reach_leaves_even_one_not_listed(
    db_session: Session, project: Project
) -> None:
    _require_postgis(db_session)
    geo = GeoBinding(kind="lat_lon", lat_property="lat", lon_property="lon")
    timed = {"natural_hazard": TimeBinding(valid_from_property="onset", valid_to_property="end")}

    def hazard(name: str, lat: float, valid_from: datetime, valid_to: datetime | None) -> Entity:
        row = _entity(db_session, project, "natural_hazard", name, lat=lat, lon=56.0)
        row.valid_from, row.valid_to = valid_from, valid_to
        return row

    # Listed hits end late; the farthest hit, past the listed limit, ends first.
    for index in range(NEARBY_LIMIT):
        hazard(
            f"Near {index}", 26.0 + index * 0.01, NOW - timedelta(days=1), NOW + timedelta(days=9)
        )
    soonest = NOW + timedelta(days=2)
    hazard("Far edge", 27.5, NOW - timedelta(days=1), soonest)
    hazard("Open ended", 26.2, NOW - timedelta(days=3), None)
    hazard("Out of reach", 40.0, NOW - timedelta(days=1), NOW + timedelta(hours=1))
    subject = _entity(db_session, project, "port", "Port", lat=26.0, lon=56.0)
    db_session.commit()
    common = dict(
        project_id=project.id,
        tenant_id=project.tenant_id,
        geo_bindings={"natural_hazard": geo},
        time_bindings=timed,
        now=NOW,
    )
    live_changes = ChangeHorizon(NOW)
    live = nearby_active(
        db_session,
        entity_id=subject.id,
        subject_binding=geo,
        subject_properties=subject.properties,
        changes=live_changes,
        **common,
    )
    assert live["available"]
    assert "Far edge" not in {row["name"] for row in live["active"]}
    assert live["total"] == NEARBY_LIMIT + 2
    assert live_changes.at == soonest
    batch_changes = {subject.id: ChangeHorizon(NOW)}
    batch = nearby_active_batch(
        db_session,
        subjects={subject.id: (geo, subject.properties)},
        horizons=batch_changes,
        **common,
    )
    assert batch[subject.id] == live
    assert batch_changes[subject.id].at == soonest
