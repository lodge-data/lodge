"""Tests for retrieval-governed ontology vocabulary resolution."""

from __future__ import annotations

import uuid

from sqlmodel import Session, col, select

from backend.core.ontology.extraction.entities import _build_extraction_prompt
from backend.core.ontology.extraction.normalization import resolve_extracted_entity_for_write
from backend.models.knowledge.entities import OntologySchema
from backend.models.knowledge.ontology_resolution_observations import (
    OBSERVATION_ENTITY_PROPERTY,
    OBSERVATION_ENTITY_TYPE,
    OBSERVATION_RELATIONSHIP_TYPE,
    RESOLUTION_UNRESOLVED,
    OntologyRawObservation,
    OntologySourceWatcher,
)
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology import create_relationship_type, create_type_definition
from backend.modules.ontology.vocabulary_resolution import (
    RawObservationInput,
    SourceWatcherInput,
    record_raw_observation,
    resolve_property_surface,
    resolve_relationship_surface,
    upsert_source_watcher,
)


def test_extraction_prompt_does_not_embed_project_ontology() -> None:
    schema = OntologySchema(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        entity_types=[
            {
                "name": "should_not_appear_entity",
                "properties": [
                    {"name": "secret_registry_field", "type": "string", "temporal": False}
                ],
            }
        ],
        relationship_types=[
            {
                "name": "should_not_appear_relationship",
                "from_type": "a",
                "to_type": "b",
            }
        ],
    )

    prompt = _build_extraction_prompt(
        "The page says Player GP: 12 and TD: 4.",
        schema,
        document_title="Roster",
    )

    assert "should_not_appear_entity" not in prompt
    assert "secret_registry_field" not in prompt
    assert "should_not_appear_relationship" not in prompt
    assert "Do not invent canonical ontology types" in prompt
    assert "raw predicate" in prompt


def test_property_resolver_maps_demo_field_drift(
    db_session: Session,
    project: Project,
) -> None:
    create_type_definition(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="person",
        display_name="Person",
        properties=[
            {
                "name": "games",
                "type": "number",
                "temporal": False,
                "aliases": ["g", "gp", "games_played"],
            },
            {
                "name": "touchdowns",
                "type": "number",
                "temporal": False,
                "aliases": ["td"],
            },
            {
                "name": "average",
                "type": "number",
                "temporal": False,
                "aliases": ["avg"],
            },
        ],
    )
    db_session.commit()

    games = resolve_property_surface(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        raw_field="GP",
        raw_value=12,
    )
    touchdowns = resolve_property_surface(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        raw_field="td",
        raw_value=4,
    )
    average = resolve_property_surface(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        raw_field="avg",
        raw_value=8.5,
    )

    assert games.resolved is True
    assert games.canonical_property_name == "games"
    assert touchdowns.canonical_property_name == "touchdowns"
    assert average.canonical_property_name == "average"
    assert all(result.confidence >= 0.86 for result in (games, touchdowns, average))


def test_extracted_entity_normalization_keeps_canonical_writers_governed(
    db_session: Session,
    project: Project,
) -> None:
    create_type_definition(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="person",
        display_name="Person",
        type_aliases=["football player"],
        properties=[
            {
                "name": "games",
                "type": "number",
                "temporal": False,
                "aliases": ["g", "gp", "games_played"],
            },
            {
                "name": "touchdowns",
                "type": "number",
                "temporal": False,
                "aliases": ["td"],
            },
        ],
    )
    db_session.commit()

    canonical = resolve_extracted_entity_for_write(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        raw_entity={
            "name": "Ada Runner",
            "type": "football player",
            "properties": {"GP": 12, "TD": 4, "unknown_metric": "watch"},
            "context": "Ada Runner GP 12 TD 4",
        },
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=uuid.uuid4(),
        source_locator={"chunk_id": "chunk-1"},
        extractor={"kind": "test"},
    )
    db_session.commit()

    assert canonical is not None
    assert canonical.entity_type == "person"
    # Resolved keys land under their canonical names; the unresolved key still
    # ATTACHES verbatim (open-world display model) - its raw observation below
    # is the triage entry that upgrades it to a typed/filterable property.
    assert canonical.properties == {
        "games": 12,
        "touchdowns": 4,
        "unknown_metric": "watch",
    }
    observations = db_session.exec(
        select(OntologyRawObservation).where(col(OntologyRawObservation.project_id) == project.id)
    ).all()
    assert {
        (observation.observation_kind, observation.raw_name, observation.resolution_status)
        for observation in observations
    } == {
        (OBSERVATION_ENTITY_TYPE, "football player", "resolved"),
        (OBSERVATION_ENTITY_PROPERTY, "GP", "resolved"),
        (OBSERVATION_ENTITY_PROPERTY, "TD", "resolved"),
        (OBSERVATION_ENTITY_PROPERTY, "unknown_metric", RESOLUTION_UNRESOLVED),
    }


def test_extracted_entity_normalization_blocks_unknown_type_canonical_write(
    db_session: Session,
    project: Project,
) -> None:
    canonical = resolve_extracted_entity_for_write(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        raw_entity={
            "name": "Ada Runner",
            "type": "internet rumor role",
            "properties": {"GP": 12},
            "context": "Ada Runner GP 12",
        },
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=uuid.uuid4(),
        source_locator={"chunk_id": "chunk-2"},
        extractor={"kind": "test"},
    )
    db_session.commit()

    assert canonical is None
    observations = db_session.exec(
        select(OntologyRawObservation).where(col(OntologyRawObservation.project_id) == project.id)
    ).all()
    assert len(observations) == 1
    assert observations[0].observation_kind == OBSERVATION_ENTITY_TYPE
    assert observations[0].raw_name == "internet rumor role"
    assert observations[0].resolution_status == RESOLUTION_UNRESOLVED
    assert observations[0].source_locator == {"chunk_id": "chunk-2"}


def test_unresolved_observation_preserves_complete_source_evidence(
    db_session: Session,
    project: Project,
) -> None:
    resolution = resolve_property_surface(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        raw_field="mystery_rating",
        raw_value="blue chip",
    )
    observation = record_raw_observation(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        observation=RawObservationInput(
            observation_kind=OBSERVATION_ENTITY_PROPERTY,
            raw_name="mystery_rating",
            raw_value={"value": "blue chip"},
            value_type="string",
            context="Very long evidence is stored in full, not as a preview.",
            table_path="table[3].tbody.tr[7].td[4]",
            nearby_labels=["Rating", "Recruiting"],
            entity_type_name="person",
            source_asset_kind="document",
            source_asset_id=uuid.uuid4(),
            source_locator={"kind": "html_table_cell", "row": 7, "column": 4},
            extractor={"kind": "test", "version": "raw-observation-v1"},
        ),
        resolution=resolution,
    )
    db_session.commit()

    row = db_session.get(OntologyRawObservation, observation.id)
    assert row is not None
    assert row.resolution_status == RESOLUTION_UNRESOLVED
    assert row.raw_value == {"value": "blue chip"}
    assert row.context == "Very long evidence is stored in full, not as a preview."
    assert row.source_locator == {"kind": "html_table_cell", "row": 7, "column": 4}
    assert row.candidate_summary == []
    assert row.cluster_key


def test_relationship_resolver_uses_aliases_and_endpoint_constraints(
    db_session: Session,
    project: Project,
) -> None:
    create_type_definition(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="person",
        display_name="Person",
    )
    create_type_definition(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="sports_team",
        display_name="Sports Team",
    )
    plays_for = create_relationship_type(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="plays_for",
        display_name="Plays for",
        from_entity_type="person",
        to_entity_type="sports_team",
        cardinality="many_to_many",
    )
    plays_for.predicate_aliases = ["member_of", "rostered_at"]
    db_session.add(plays_for)
    create_relationship_type(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="has_player",
        display_name="Has player",
        from_entity_type="sports_team",
        to_entity_type="person",
        cardinality="many_to_many",
    )
    db_session.commit()

    resolved = resolve_relationship_surface(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        raw_predicate="member_of",
        from_entity_type="person",
        to_entity_type="sports_team",
    )
    inverse = resolve_relationship_surface(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        raw_predicate="member_of",
        from_entity_type="sports_team",
        to_entity_type="person",
    )

    assert resolved.resolved is True
    assert resolved.canonical_relationship_type == "plays_for"
    assert [candidate.relationship_type for candidate in resolved.candidates] == ["plays_for"]
    assert inverse.resolved is False
    assert all(candidate.relationship_type != "plays_for" for candidate in inverse.candidates)


def test_relationship_resolver_treats_wildcard_query_endpoint_as_unconstrained(
    db_session: Session,
    project: Project,
) -> None:
    """A '*' QUERY endpoint means "any type": it must not hard-reject
    concrete-typed relationship definitions (symmetric with a wildcard
    DECLARED endpoint)."""

    create_type_definition(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="person",
        display_name="Person",
    )
    create_type_definition(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="sports_team",
        display_name="Sports Team",
    )
    create_relationship_type(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="plays_for",
        display_name="Plays for",
        from_entity_type="person",
        to_entity_type="sports_team",
        cardinality="many_to_many",
    )
    db_session.commit()

    resolution = resolve_relationship_surface(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        raw_predicate="plays_for",
        from_entity_type="*",
        to_entity_type="*",
    )

    assert resolution.resolved is True
    assert resolution.canonical_relationship_type == "plays_for"


def test_source_watcher_upsert_is_idempotent_for_resolved_observation(
    db_session: Session,
    project: Project,
) -> None:
    source_asset_id = uuid.uuid4()
    create_relationship_type(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="plays_for",
        display_name="Plays for",
        from_entity_type="*",
        to_entity_type="*",
        cardinality="many_to_many",
    )
    db_session.flush()
    resolution = resolve_relationship_surface(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        raw_predicate="plays_for",
    )
    observation = record_raw_observation(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        observation=RawObservationInput(
            observation_kind=OBSERVATION_RELATIONSHIP_TYPE,
            raw_name="plays_for",
            source_asset_kind="document",
            source_asset_id=source_asset_id,
            source_locator={"chunk_id": "abc", "quote": "A plays for B"},
        ),
        resolution=resolution,
    )
    assert observation.resolution_status == "resolved"

    first = upsert_source_watcher(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        watcher=SourceWatcherInput(
            observation_id=observation.id,
            source_asset_kind="document",
            source_asset_id=source_asset_id,
            source_locator={"chunk_id": "abc", "quote": "A plays for B"},
            target_kind="relationship_type",
            target_relationship_type="plays_for",
            refresh_reason="initial_resolution",
        ),
    )
    second = upsert_source_watcher(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        watcher=SourceWatcherInput(
            observation_id=observation.id,
            source_asset_kind="document",
            source_asset_id=source_asset_id,
            source_locator={"chunk_id": "abc", "quote": "A plays for B"},
            target_kind="relationship_type",
            target_relationship_type="plays_for",
            refresh_reason="source_refreshed",
        ),
    )
    db_session.commit()

    rows = db_session.exec(
        select(OntologySourceWatcher).where(col(OntologySourceWatcher.project_id) == project.id)
    ).all()
    assert len(rows) == 1
    assert first.id == second.id == rows[0].id
    assert rows[0].source_locator_fingerprint
    assert rows[0].status == "fresh"
    assert rows[0].refresh_reason == "source_refreshed"
