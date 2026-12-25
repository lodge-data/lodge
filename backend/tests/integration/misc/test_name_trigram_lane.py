"""The index-assisted name_trigram lane: bounded, batch-stable, scope-respecting."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.candidates.name_trigram_lane import (
    intersectable_property_rules,
    name_trigram_shard_pairs,
)
from backend.modules.ontology.identity_resolution.type_scope import candidate_type_scope
from backend.modules.ontology.identity_resolution.types import InvalidResolutionContractError

pytestmark = pytest.mark.integration

_TEAM_RULE = {"kind": "conflicting_property", "path": "team", "blocking": True}


def _entity(project: Project, name: str, *, team: str, entity_type: str = "player") -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        aliases=[],
        properties={"team": team},
        mention_count=1,
    )


def _pairs(session: Session, project: Project, **kwargs) -> set[frozenset[str]]:
    scope = candidate_type_scope(
        session, tenant_id=project.tenant_id, project_id=project.id, entity_type="player"
    )
    shard_count = kwargs.pop("shard_count", 1)
    found: set[frozenset[str]] = set()
    for index in range(shard_count):
        result = name_trigram_shard_pairs(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            scope=scope,
            shard_count=shard_count,
            shard_index=index,
            **{"threshold": 0.5, "top_k": 10, "property_rules": None, **kwargs},
        )
        found |= {frozenset(key.split(":")) for key in result.pair_keys}
    return found


def _ids(*entities: Entity) -> frozenset[str]:
    return frozenset(str(entity.id) for entity in entities)


def test_lane_finds_typos_within_scope_and_restores_session_settings(
    db_session: Session, project: Project
) -> None:
    jonathan = _entity(project, "Jonathan Smith", team="Bears")
    jonathon = _entity(project, "Jonathon Smith", team="Bears")
    traded = _entity(project, "Jonathan Smyth", team="Lions")
    unrelated = _entity(project, "Mike Okonkwo", team="Bears")
    other_type = _entity(project, "Jonathan Smith", team="Bears", entity_type="game")
    archived = _entity(project, "Jonathan Smithe", team="Bears")
    archived.archived_at = datetime.now(timezone.utc)
    db_session.add_all([jonathan, jonathon, traded, unrelated, other_type, archived])
    db_session.commit()
    setting = text("SELECT current_setting('statement_timeout')")
    before = db_session.execute(setting).scalar()

    pairs = _pairs(db_session, project)

    assert _ids(jonathan, jonathon) in pairs
    assert _ids(jonathan, traded) in pairs
    every_id = {member for pair in pairs for member in pair}
    assert str(unrelated.id) not in every_id
    assert str(other_type.id) not in every_id
    assert str(archived.id) not in every_id
    assert db_session.execute(setting).scalar() == before

    # Batching is a partition of the sources, never a change in the answer.
    assert _pairs(db_session, project, shard_count=3) == pairs

    # A blocking team rule removes the pair the cannot-link rule would reject.
    blocked = _pairs(db_session, project, property_rules=[_TEAM_RULE])
    assert _ids(jonathan, jonathon) in blocked
    assert _ids(jonathan, traded) not in blocked

    # top_k bounds each source's neighbours: one per source here.
    nearest = _pairs(db_session, project, top_k=1)
    assert nearest <= pairs
    assert len(nearest) <= 3


def test_only_exact_sql_property_rules_are_intersected() -> None:
    assert intersectable_property_rules(
        [
            _TEAM_RULE,
            {**_TEAM_RULE, "path": ["roster", "position"]},
            {**_TEAM_RULE, "path": "city", "normalization": "location_name"},
            {**_TEAM_RULE, "path": "club", "value_aliases": {"NYG": "Giants"}},
            {"kind": "conflicting_property", "path": "league"},
            {"kind": "conflicting_hard_identifier", "namespaces": ["nfl_id"]},
        ]
    ) == [["team"], ["roster", "position"]]


def test_statement_timeout_is_reported_with_the_fix(db_session: Session, project: Project) -> None:
    db_session.add_all([_entity(project, f"Player Number {i}", team="Bears") for i in range(400)])
    db_session.commit()
    scope = candidate_type_scope(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_type="player"
    )
    with pytest.raises(InvalidResolutionContractError, match="name_trigram_threshold"):
        name_trigram_shard_pairs(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            scope=scope,
            threshold=0.2,
            top_k=10,
            shard_count=1,
            shard_index=0,
            property_rules=None,
            statement_timeout_ms=1,
        )
