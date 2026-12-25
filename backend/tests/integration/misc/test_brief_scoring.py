"""The scheduled scorer writes the number the card shows, once per hour, and
the brief reads it back as a trend."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_timeseries_observations import EntityTimeSeriesObservation
from backend.models.projects.projects import Project
from backend.modules.ontology import create_type_definition
from backend.modules.ontology.entity_types.crud import update_type_definition
from backend.modules.ontology.insights.brief_read import compute_entity_brief
from backend.modules.ontology.insights.scoring import (
    brief_config,
    briefed_types,
    record_brief_scores,
    score_bucket,
)
from backend.modules.ontology.insights.service import (
    BRIEF_SCORE_PROPERTY,
    recorded_scores,
)
from backend.modules.ontology.relationship_types import create_relationship_type

NOW = datetime(2026, 9, 18, 22, 30, tzinfo=timezone.utc)


def _declare(session: Session, project: Project) -> None:
    create_type_definition(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="country",
        display_name="Country",
        properties=[{"name": "cii_score", "type": "number", "temporal": False}],
    )
    chokepoint = create_type_definition(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="route_chokepoint",
        display_name="Chokepoint",
    )
    update_type_definition(
        session,
        type_id=chokepoint.id,
        summary_card={"brief": {"score_property": "cii_score"}},
    )
    create_type_definition(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="plain",
        display_name="Plain",
    )
    create_relationship_type(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="chokepoint_borders_country",
        display_name="Borders",
        from_entity_type="route_chokepoint",
        to_entity_type="country",
        cardinality="many_to_many",
    )
    session.commit()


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


def _observations(session: Session, entity: Entity) -> list[EntityTimeSeriesObservation]:
    return list(
        session.exec(
            select(EntityTimeSeriesObservation)
            .where(col(EntityTimeSeriesObservation.entity_id) == entity.id)
            .where(col(EntityTimeSeriesObservation.property_name) == BRIEF_SCORE_PROPERTY)
            .order_by(col(EntityTimeSeriesObservation.observed_at))
        ).all()
    )


class TestBriefConfig:
    def test_reads_true_an_object_or_nothing(self) -> None:
        assert brief_config({"brief": True}) == {}
        assert brief_config({"brief": {"score_property": "x"}}) == {"score_property": "x"}
        assert brief_config({"fields": ["a"]}) is None
        assert brief_config(None) is None

    def test_one_bucket_per_hour(self) -> None:
        assert score_bucket(NOW) == "2026-09-18T22"
        assert score_bucket(NOW + timedelta(minutes=29)) == score_bucket(NOW)
        assert score_bucket(NOW + timedelta(minutes=30)) != score_bucket(NOW)


class TestRecordBriefScores:
    def test_scorer_preserves_card_score_without_reading_card_details(
        self, db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from backend.modules.ontology.insights import brief_read

        _declare(db_session, project)
        country = _entity(db_session, project, "country", "Country", cii_score=60)
        crossing = _entity(db_session, project, "route_chokepoint", "Crossing")
        unobserved = _entity(db_session, project, "route_chokepoint", "Unobserved")
        db_session.add(
            EntityRelationship(
                project_id=project.id,
                tenant_id=project.tenant_id,
                from_entity_id=crossing.id,
                to_entity_id=country.id,
                relationship_type="chokepoint_borders_country",
            )
        )
        db_session.commit()
        card = compute_entity_brief(
            db_session,
            entity=crossing,
            project=project,
            score_property="cii_score",
            signal_days=7,
            now=NOW,
        )
        assert card["score"]["value"] == 30
        assert card["relationships"]
        assert "trend" in card

        def presentation_read(*_args, **_kwargs):
            raise AssertionError("The scorer must not read or render card details")

        for name in (
            "neighbour_surroundings",
            "brief_score_trend",
            "learned_scores",
            "group_relationships",
        ):
            monkeypatch.setattr(brief_read, name, presentation_read)
        [briefed] = [b for b in briefed_types(db_session) if b.project_id == project.id]
        result = record_brief_scores(db_session, briefed=briefed, now=NOW)
        db_session.commit()
        assert (result["scored"], result["unscored"]) == (1, 1)
        [observation] = _observations(db_session, crossing)
        assert observation.value == card["score"]["value"]
        assert "linked_score" in observation.evidence
        assert _observations(db_session, unobserved) == []

    def test_scores_only_briefed_types_and_replays_inside_the_hour(
        self, db_session: Session, project: Project
    ) -> None:
        _declare(db_session, project)
        china = _entity(db_session, project, "country", "China", cii_score=29.5)
        bohai = _entity(db_session, project, "route_chokepoint", "Bohai Strait")
        lonely = _entity(db_session, project, "route_chokepoint", "Nowhere Strait")
        db_session.add(
            EntityRelationship(
                project_id=project.id,
                tenant_id=project.tenant_id,
                from_entity_id=bohai.id,
                to_entity_id=china.id,
                relationship_type="chokepoint_borders_country",
            )
        )
        db_session.commit()

        briefed = briefed_types(db_session)
        assert [
            (b.entity_type, b.score_property) for b in briefed if b.project_id == project.id
        ] == [("route_chokepoint", "cii_score")]
        [chokepoints] = [b for b in briefed if b.project_id == project.id]

        first = record_brief_scores(db_session, briefed=chokepoints, now=NOW)
        db_session.commit()
        assert (first["scored"], first["unscored"], first["replayed"]) == (1, 1, 0)
        [row] = _observations(db_session, bohai)
        assert row.value == 14.8  # 29.5 x 0.5, the only part with anything to read
        assert "linked_score" in row.evidence
        assert _observations(db_session, lonely) == []  # nothing observed is not a calm zero

        again = record_brief_scores(
            db_session, briefed=chokepoints, now=NOW + timedelta(minutes=10)
        )
        db_session.commit()
        assert (again["scored"], again["replayed"]) == (0, 1)
        assert len(_observations(db_session, bohai)) == 1

        later = record_brief_scores(db_session, briefed=chokepoints, now=NOW + timedelta(hours=1))
        db_session.commit()
        assert later["scored"] == 1
        assert len(_observations(db_session, bohai)) == 2

    def test_a_bounded_pass_rotates_through_the_type(
        self, db_session: Session, project: Project
    ) -> None:
        """Two chokepoints, one per pass: the second pass scores the one the
        first left out, and the third comes back to the first."""

        _declare(db_session, project)
        china = _entity(db_session, project, "country", "China", cii_score=40)
        first = _entity(db_session, project, "route_chokepoint", "Alpha Strait")
        second = _entity(db_session, project, "route_chokepoint", "Beta Strait")
        for source in (first, second):
            db_session.add(
                EntityRelationship(
                    project_id=project.id,
                    tenant_id=project.tenant_id,
                    from_entity_id=source.id,
                    to_entity_id=china.id,
                    relationship_type="chokepoint_borders_country",
                )
            )
        db_session.commit()
        [chokepoints] = [b for b in briefed_types(db_session) if b.project_id == project.id]
        for hour in range(3):
            record_brief_scores(
                db_session, briefed=chokepoints, now=NOW + timedelta(hours=hour), limit=1
            )
            db_session.commit()
        assert len(_observations(db_session, first)) + len(_observations(db_session, second)) == 3
        assert {len(_observations(db_session, first)), len(_observations(db_session, second))} == {
            1,
            2,
        }

    @pytest.mark.usefixtures("acting_admin")
    def test_the_brief_reads_the_recorded_scores_back_as_a_trend(
        self, db_session: Session, project: Project
    ) -> None:
        _declare(db_session, project)
        china = _entity(db_session, project, "country", "China", cii_score=20)
        bohai = _entity(db_session, project, "route_chokepoint", "Bohai Strait")
        db_session.add(
            EntityRelationship(
                project_id=project.id,
                tenant_id=project.tenant_id,
                from_entity_id=bohai.id,
                to_entity_id=china.id,
                relationship_type="chokepoint_borders_country",
            )
        )
        db_session.commit()
        [chokepoints] = [b for b in briefed_types(db_session) if b.project_id == project.id]
        record_brief_scores(db_session, briefed=chokepoints, now=NOW - timedelta(days=3))
        china.properties = {"cii_score": 60}
        db_session.add(china)
        db_session.commit()
        record_brief_scores(db_session, briefed=chokepoints, now=NOW)
        db_session.commit()

        brief = compute_entity_brief(
            db_session,
            entity=bohai,
            project=project,
            score_property="cii_score",
            signal_days=7,
            now=NOW + timedelta(minutes=1),
        )
        trend = brief["trend"]
        assert trend["property"] == BRIEF_SCORE_PROPERTY
        assert [p["value"] for p in trend["points"]] == [10.0, 30.0]
        assert trend["delta"] == 20.0
        assert brief["score"]["value"] == 30.0


class TestRecordedScores:
    def test_lists_latest_scores_biggest_move_first(
        self, db_session: Session, project: Project
    ) -> None:
        _declare(db_session, project)
        china = _entity(db_session, project, "country", "China", cii_score=20)
        steady = _entity(db_session, project, "country", "Oman", cii_score=50)
        bohai = _entity(db_session, project, "route_chokepoint", "Bohai Strait")
        hormuz = _entity(db_session, project, "route_chokepoint", "Hormuz")
        for source, target in ((bohai, china), (hormuz, steady)):
            db_session.add(
                EntityRelationship(
                    project_id=project.id,
                    tenant_id=project.tenant_id,
                    from_entity_id=source.id,
                    to_entity_id=target.id,
                    relationship_type="chokepoint_borders_country",
                )
            )
        db_session.commit()
        [chokepoints] = [b for b in briefed_types(db_session) if b.project_id == project.id]
        record_brief_scores(db_session, briefed=chokepoints, now=NOW - timedelta(days=3))
        china.properties = {"cii_score": 60}
        db_session.add(china)
        db_session.commit()
        record_brief_scores(db_session, briefed=chokepoints, now=NOW)
        db_session.commit()

        rows = recorded_scores(
            db_session,
            project=project,
            entity_type="route_chokepoint",
            now=NOW + timedelta(minutes=1),
            limit=10,
        )
        assert [(r["name"], r["score"], r["delta"], r["band"]) for r in rows] == [
            ("Bohai Strait", 30.0, 20.0, "elevated"),
            ("Hormuz", 25.0, 0.0, "elevated"),
        ]
        # One reading per day: the week's shape rides beside the number.
        assert [r["points"] for r in rows] == [[10.0, 30.0], [25.0, 25.0]]
        assert (
            recorded_scores(
                db_session,
                project=project,
                entity_type="country",
                now=NOW,
                limit=10,
            )
            == []
        )  # countries are not briefed, so nothing was recorded for them

    def test_one_reading_has_no_delta(self, db_session: Session, project: Project) -> None:
        _declare(db_session, project)
        china = _entity(db_session, project, "country", "China", cii_score=40)
        bohai = _entity(db_session, project, "route_chokepoint", "Bohai Strait")
        db_session.add(
            EntityRelationship(
                project_id=project.id,
                tenant_id=project.tenant_id,
                from_entity_id=bohai.id,
                to_entity_id=china.id,
                relationship_type="chokepoint_borders_country",
            )
        )
        db_session.commit()
        [chokepoints] = [b for b in briefed_types(db_session) if b.project_id == project.id]
        record_brief_scores(db_session, briefed=chokepoints, now=NOW)
        db_session.commit()
        [row] = recorded_scores(
            db_session,
            project=project,
            entity_type=None,
            now=NOW + timedelta(minutes=1),
            limit=10,
        )
        assert (row["score"], row["delta"]) == (20.0, None)
