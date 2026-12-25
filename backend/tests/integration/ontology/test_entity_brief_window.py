"""A hub's brief keeps every kind of connection in view: the neighbour window
is read per relationship type, and mention edges never crowd the rest out."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlmodel import Session, select

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.modules.ontology import create_type_definition
from backend.modules.ontology.insights import brief_read as service
from backend.modules.ontology.insights.brief_read import compute_entity_brief
from backend.modules.ontology.relationship_types import create_relationship_type

NOW = datetime(2026, 9, 18, 23, 30, tzinfo=timezone.utc)


def _entity(session: Session, project: Project, entity_type: str, name: str, **props) -> Entity:
    row = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type=entity_type,
        canonical_name=name,
        properties=props,
    )
    session.add(row)
    session.flush()
    return row


def _edge(session: Session, project: Project, source: Entity, target: Entity, kind: str) -> None:
    session.add(
        EntityRelationship(
            project_id=project.id,
            tenant_id=project.tenant_id,
            from_entity_id=source.id,
            to_entity_id=target.id,
            relationship_type=kind,
        )
    )


def test_a_hub_keeps_every_connection_kind_beside_a_flood_of_mentions(
    db_session: Session, project: Project, monkeypatch
) -> None:
    for name, props in (
        ("country", []),
        ("news_item", [{"name": "headline", "type": "string", "temporal": False}]),
        ("infrastructure_asset", []),
        ("route_chokepoint", []),
    ):
        create_type_definition(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=name,
            display_name=name,
            properties=props,
        )
    for name, src, dst, policy in (
        (
            "news_mentions_country",
            "news_item",
            "country",
            {"mode": "text_mention", "text_property": "headline"},
        ),
        ("asset_located_in_country", "infrastructure_asset", "country", None),
        ("chokepoint_borders_country", "route_chokepoint", "country", None),
    ):
        create_relationship_type(
            db_session,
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
    china = _entity(db_session, project, "country", "China")
    for i in range(30):
        _edge(
            db_session,
            project,
            _entity(db_session, project, "news_item", f"Headline {i}", headline=f"China {i}"),
            china,
            "news_mentions_country",
        )
    for i in range(12):
        _edge(
            db_session,
            project,
            _entity(db_session, project, "infrastructure_asset", f"Port {i}"),
            china,
            "asset_located_in_country",
        )
    _edge(
        db_session,
        project,
        _entity(db_session, project, "route_chokepoint", "Bohai Strait"),
        china,
        "chokepoint_borders_country",
    )
    db_session.commit()

    # A window small enough that the mentions alone would fill it.
    monkeypatch.setattr(service, "BRIEF_RELATIONSHIP_LIMIT", 10)
    brief = compute_entity_brief(
        db_session,
        entity=china,
        project=project,
        score_property=None,
        signal_days=7,
        now=NOW,
    )
    groups = {g["relationship_type"]: g for g in brief["relationships"]}
    assert set(groups) == {
        "news_mentions_country",
        "asset_located_in_country",
        "chokepoint_borders_country",
    }
    assert (
        groups["news_mentions_country"]["total"],
        len(groups["news_mentions_country"]["entities"]),
    ) == (30, 6)
    assert (
        groups["asset_located_in_country"]["total"],
        len(groups["asset_located_in_country"]["entities"]),
    ) == (12, 6)
    assert groups["chokepoint_borders_country"]["total"] == 1
    assert brief["relationships_total"] == 43
    # Mentions are signals, never activity, and the signal count is the whole window.
    assert brief["signal_source"] == "text_mention"
    assert brief["activity"]["active"] == []


def test_the_brief_places_what_is_active_nearby_and_survives_a_database_without_postgis(
    db_session: Session, project: Project
) -> None:
    create_type_definition(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="route_chokepoint",
        display_name="route_chokepoint",
        properties=[
            {"name": "lat", "type": "number", "temporal": False},
            {"name": "lon", "type": "number", "temporal": False},
        ],
        geo_binding={"kind": "lat_lon", "lat_property": "lat", "lon_property": "lon"},
    )
    create_type_definition(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="natural_hazard",
        display_name="natural_hazard",
        properties=[
            {"name": "lat", "type": "number", "temporal": False},
            {"name": "lon", "type": "number", "temporal": False},
            {"name": "onset", "type": "date", "temporal": False},
            {"name": "expires", "type": "date", "temporal": False},
        ],
        geo_binding={"kind": "lat_lon", "lat_property": "lat", "lon_property": "lon"},
        time_binding={"valid_from_property": "onset", "valid_to_property": "expires"},
    )
    hormuz = _entity(
        db_session, project, "route_chokepoint", "Strait of Hormuz", lat=26.5, lon=56.25
    )
    close = _entity(db_session, project, "natural_hazard", "Dust storm", lat=27.0, lon=56.5)
    close.valid_from, close.valid_to = NOW - timedelta(days=1), NOW + timedelta(days=2)
    far = _entity(db_session, project, "natural_hazard", "Typhoon", lat=22.0, lon=120.0)
    far.valid_from, far.valid_to = NOW - timedelta(days=1), NOW + timedelta(days=2)
    over = _entity(db_session, project, "natural_hazard", "Old flood", lat=26.6, lon=56.3)
    over.valid_from, over.valid_to = NOW - timedelta(days=9), NOW - timedelta(days=3)
    db_session.commit()

    def read(include_nearby: bool) -> dict:
        return compute_entity_brief(
            db_session,
            entity=hormuz,
            project=project,
            score_property=None,
            signal_days=7,
            now=NOW,
            include_nearby=include_nearby,
        )

    # The scorer's read carries no proximity: distance is context, not a score.
    assert "nearby" not in read(False)
    nearby = read(True)["nearby"]
    assert nearby["radius_km"] == 300
    if nearby["available"]:
        # PostGIS present: the storm beside it, not the typhoon or the flood that ended.
        assert [row["name"] for row in nearby["active"]] == ["Dust storm"]
        assert nearby["total"] == 1
        assert 0 < nearby["active"][0]["km"] < 100
    else:
        # No PostGIS (the pgvector test image): the section says so and
        # the rest of the brief still answers.
        assert nearby["active"] == [] and nearby["total"] == 0
    # A failed spatial query must not poison the session for what follows.
    assert db_session.exec(select(Entity).where(Entity.id == hormuz.id)).first() is not None


def test_a_neighbour_reports_what_is_active_and_reported_around_it(
    db_session: Session, project: Project
) -> None:
    """An instrument tracks wheat; wheat moves through a strait; a storm sits
    on the strait and a headline names it. The instrument's brief names
    wheat with a strait beside it, and the strait carries "1 active, 1 news":
    the second ring that explains a move without a model."""
    for name, props, time_binding in (
        ("market_instrument", [], None),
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
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=name,
            display_name=name,
            properties=props,
            **({"time_binding": time_binding} if time_binding else {}),
        )
    for name, src, dst, policy in (
        ("instrument_tracks_commodity", "market_instrument", "commodity", None),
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
            db_session,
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
    wheat_futures = _entity(db_session, project, "market_instrument", "Wheat futures")
    wheat = _entity(db_session, project, "commodity", "Wheat")
    hormuz = _entity(db_session, project, "route_chokepoint", "Strait of Hormuz")
    storm = _entity(db_session, project, "natural_hazard", "Dust storm")
    storm.valid_from, storm.valid_to = NOW - timedelta(days=1), NOW + timedelta(days=2)
    headline = _entity(db_session, project, "news_item", "Hormuz shipping slows")
    headline.valid_from = NOW - timedelta(hours=6)
    _edge(db_session, project, wheat_futures, wheat, "instrument_tracks_commodity")
    _edge(db_session, project, hormuz, wheat, "chokepoint_carries_commodity")
    _edge(db_session, project, storm, hormuz, "hazard_threatens_chokepoint")
    _edge(db_session, project, headline, hormuz, "news_mentions_route_chokepoint")
    db_session.commit()

    def brief_of(entity: Entity) -> dict:
        return compute_entity_brief(
            db_session,
            entity=entity,
            project=project,
            score_property=None,
            signal_days=7,
            now=NOW,
        )

    wheat_brief = brief_of(wheat)
    strait = next(
        e
        for g in wheat_brief["relationships"]
        for e in g["entities"]
        if e["name"] == "Strait of Hormuz"
    )
    assert (strait["active_count"], strait["mention_count"]) == (1, 1)
    instrument_brief = brief_of(wheat_futures)
    [tracks] = instrument_brief["relationships"]
    assert tracks["entities"][0]["name"] == "Wheat"
    # Wheat itself has nothing timed beside it; the strait is where the
    # activity is, one ring further out, which the card reads from wheat's brief.
    assert tracks["entities"][0]["active_count"] == 0


def test_grouped_brief_windows_keep_per_kind_limits_and_complete_totals(
    db_session: Session, project: Project
) -> None:
    from sqlalchemy import event

    from backend.modules.ontology.read_models.revision_entity_relationship_windows import (
        canonical_relationship_windows_for_entities,
    )

    subject = _entity(db_session, project, "person", "Subject")
    empty = _entity(db_session, project, "person", "No links")
    for kind, count in (("owns", 4), ("mentions", 3)):
        for index in range(count):
            _edge(
                db_session,
                project,
                subject,
                _entity(db_session, project, "asset", f"{kind} {index}"),
                kind,
            )
    db_session.commit()
    statements = []

    def capture(_connection, _cursor, statement, _parameters, _context, _many):
        if "eligible_relationships AS" in statement:
            statements.append(statement)

    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", capture)
    try:
        result = canonical_relationship_windows_for_entities(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_ids=[subject.id, empty.id],
            limit_per_entity=2,
            group_by_relationship_type=True,
            type_limits={"mentions": 1},
        )
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert result[subject.id].type_totals == {"owns": 4, "mentions": 3}
    assert result[subject.id].total == 7
    assert len(result[subject.id].rows) == 3
    assert result[empty.id].type_totals == {}
    assert result[empty.id].rows == []
    assert len(statements) == 1
