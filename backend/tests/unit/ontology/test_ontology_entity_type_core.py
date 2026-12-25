"""Entity-type governance: alias map and canonicalization."""

from __future__ import annotations

from sqlmodel import Session

from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_type_core import (
    entity_type_alias_map,
    normalize_entity_type,
    resolve_entity_type,
)


def _definition(project: Project, name: str, aliases: list[str], **kw) -> EntityTypeDefinition:
    return EntityTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        display_name=name.title(),
        type_aliases=aliases,
        **kw,
    )


def test_alias_map_resolves_variants_to_canonical(
    db_session: Session, project: Project
) -> None:
    db_session.add(_definition(project, "sports_team", ["team", "Football Team"]))
    db_session.flush()

    alias_map = entity_type_alias_map(db_session, project_id=project.id)

    assert resolve_entity_type("team", alias_map) == "sports_team"
    assert resolve_entity_type("Football-Team", alias_map) == "sports_team"
    # A definition's own name round-trips.
    assert resolve_entity_type("sports_team", alias_map) == "sports_team"
    # Unmapped types pass through normalized -- governance never blocks data.
    assert resolve_entity_type("Locomotive Works", alias_map) == "locomotive_works"
    assert resolve_entity_type("", alias_map) == "unknown"


def test_ambiguous_alias_resolves_to_neither(db_session: Session, project: Project) -> None:
    db_session.add(_definition(project, "sports_team", ["club"]))
    db_session.add(_definition(project, "social_club", ["club"]))
    db_session.flush()

    alias_map = entity_type_alias_map(db_session, project_id=project.id)

    # Two active definitions claim 'club': a governance conflict that
    # should surface, not be decided by a coin flip.
    assert resolve_entity_type("club", alias_map) == "club"


def test_deprecated_definitions_do_not_resolve(
    db_session: Session, project: Project
) -> None:
    import datetime

    row = _definition(
        project,
        "sports_team",
        ["team"],
        deprecated_at=datetime.datetime.now(datetime.UTC),
    )
    db_session.add(row)
    db_session.flush()

    alias_map = entity_type_alias_map(db_session, project_id=project.id)

    assert resolve_entity_type("team", alias_map) == "team"


def test_normalize_entity_type() -> None:
    assert normalize_entity_type("  Sports Team ") == "sports_team"
    assert normalize_entity_type("FOOTBALL--TEAM") == "football_team"
