"""Text-mention linking end to end: declared on the relationship type, edges
written through the projection contract, nothing written twice."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.projects.projects import Project
from backend.modules.ontology import create_type_definition
from backend.modules.ontology.inferred_relationships.candidates import enabled_relationship_types
from backend.modules.ontology.mentions.text_mention import (
    link_project_text_mentions,
    link_text_mentions,
    text_mention_projects,
    text_mention_relationship_types,
)
from backend.modules.ontology.relationship_types import create_relationship_type

NOW = datetime(2026, 9, 18, 20, 0, tzinfo=timezone.utc)


def _entity(session: Session, project: Project, entity_type: str, name: str, **props) -> Entity:
    row = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type=entity_type,
        canonical_name=name,
        aliases=list(props.pop("aliases", [])),
        properties=props,
        valid_from=props.get("published_at") and datetime.fromisoformat(props["published_at"]),
    )
    session.add(row)
    session.flush()
    return row


def _declare(session: Session, project: Project) -> None:
    for name in ("news_item", "country"):
        create_type_definition(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=name,
            display_name=name,
            properties=[
                {"name": "headline", "type": "string", "temporal": False},
                {"name": "published_at", "type": "date", "temporal": False},
            ],
        )
    create_relationship_type(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="news_mentions_country",
        display_name="Mentions",
        from_entity_type="news_item",
        to_entity_type="country",
        cardinality="many_to_many",
        inference_enabled=True,
        inference_policy={"mode": "text_mention", "text_property": "headline"},
    )
    session.commit()


def _edges(session: Session, project: Project) -> list[EntityRelationship]:
    return list(
        session.exec(
            select(EntityRelationship)
            .where(col(EntityRelationship.project_id) == project.id)
            .where(col(EntityRelationship.relationship_type) == "news_mentions_country")
        ).all()
    )


class TestTextMentionLinking:
    def test_links_each_named_target_once_through_one_projection_run(
        self, db_session: Session, project: Project
    ) -> None:
        _declare(db_session, project)
        china = _entity(db_session, project, "country", "China", aliases=["PRC"])
        iran = _entity(db_session, project, "country", "Iran")
        _entity(db_session, project, "country", "Oman")
        recent = _entity(
            db_session,
            project,
            "news_item",
            "China warns Iran over Hormuz",
            headline="China warns Iran over Hormuz",
            published_at="2026-09-18T09:00:00+00:00",
        )
        old = _entity(
            db_session,
            project,
            "news_item",
            "Iran election",
            headline="Iran election",
            published_at="2026-08-01T09:00:00+00:00",
        )
        _entity(
            db_session,
            project,
            "news_item",
            "Nothing here",
            headline="Markets flat",
            published_at="2026-09-18T10:00:00+00:00",
        )
        db_session.commit()

        [relationship_type] = text_mention_relationship_types(
            db_session, project_id=project.id, tenant_id=project.tenant_id
        )
        summary = link_text_mentions(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            relationship_type=relationship_type,
            since=NOW - timedelta(days=2),
        )
        db_session.commit()
        assert (summary.sources_scanned, summary.sources_with_mentions, summary.edges_created) == (
            2,
            1,
            2,
        )
        edges = _edges(db_session, project)
        assert {(e.from_entity_id, e.to_entity_id) for e in edges} == {
            (recent.id, china.id),
            (recent.id, iran.id),
        }
        by_target = {e.to_entity_id: e for e in edges}
        assert by_target[china.id].properties["match"] == "China"
        assert by_target[china.id].projector_id == "text_mention:news_mentions_country"
        assert by_target[china.id].valid_from == recent.valid_from
        run = db_session.get(OntologyProjectionRun, summary.run_id)
        assert run is not None and run.source_asset_id == relationship_type.id
        # The window excluded the August item; a backfill picks it up.
        assert old.id not in by_target and all(e.from_entity_id != old.id for e in edges)

    def test_a_second_pass_and_a_backfill_write_nothing_twice(
        self, db_session: Session, project: Project
    ) -> None:
        _declare(db_session, project)
        _entity(db_session, project, "country", "Iran")
        _entity(
            db_session,
            project,
            "news_item",
            "Iran election",
            headline="Iran election",
            published_at="2026-08-01T09:00:00+00:00",
        )
        _entity(
            db_session,
            project,
            "news_item",
            "Iran again",
            headline="Iran again",
            published_at="2026-09-18T09:00:00+00:00",
        )
        db_session.commit()
        first = link_project_text_mentions(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            since=NOW - timedelta(days=2),
        )
        db_session.commit()
        assert [s.edges_created for s in first] == [1]
        again = link_project_text_mentions(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            since=NOW - timedelta(days=2),
        )
        db_session.commit()
        assert [(s.edges_created, s.edges_existing) for s in again] == [(0, 1)]
        backfill = link_project_text_mentions(
            db_session, project_id=project.id, tenant_id=project.tenant_id, since=None
        )
        db_session.commit()
        assert [(s.sources_scanned, s.edges_created, s.edges_existing) for s in backfill] == [
            (2, 1, 1)
        ]
        assert len(_edges(db_session, project)) == 2

    def test_an_alias_names_the_entity_and_a_shared_name_names_no_one(
        self, db_session: Session, project: Project
    ) -> None:
        _declare(db_session, project)
        china = _entity(db_session, project, "country", "China", aliases=["Middle Kingdom"])
        _entity(db_session, project, "country", "Georgia")
        _entity(db_session, project, "country", "Georgia")  # the US state's namesake: ambiguous
        _entity(
            db_session,
            project,
            "news_item",
            "x",
            headline="Middle Kingdom and Georgia trade",
            published_at="2026-09-18T09:00:00+00:00",
        )
        db_session.commit()
        [summary] = link_project_text_mentions(
            db_session, project_id=project.id, tenant_id=project.tenant_id, since=None
        )
        db_session.commit()
        assert summary.edges_created == 1
        [edge] = _edges(db_session, project)
        assert (edge.to_entity_id, edge.properties["match"]) == (china.id, "Middle Kingdom")

    def test_text_mention_types_are_not_offered_to_the_agent_stage(
        self, db_session: Session, project: Project
    ) -> None:
        _declare(db_session, project)
        assert (
            enabled_relationship_types(
                db_session, tenant_id=project.tenant_id, project_id=project.id
            )
            == []
        )
        assert [
            t.name
            for t in text_mention_relationship_types(
                db_session, project_id=project.id, tenant_id=project.tenant_id
            )
        ] == ["news_mentions_country"]
        assert (project.id, project.tenant_id) in text_mention_projects(db_session)
