"""Relationship core: predicate resolution, edge identity, conflicts."""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.models.knowledge.relationship_type_definitions import (
    RelationshipTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.relationship_core import (
    EdgeAssertion,
    detect_edge_conflicts,
    normalize_predicate,
    relationship_identity_key,
    resolve_predicate,
)


def _definition(
    project: Project,
    name: str,
    *,
    aliases: list[str] | None = None,
    deprecated: bool = False,
) -> RelationshipTypeDefinition:
    from backend.models.base import utcnow

    return RelationshipTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        display_name=name.replace("_", " ").title(),
        from_entity_type="*",
        to_entity_type="*",
        cardinality="many_to_many",
        predicate_aliases=aliases or [],
        deprecated_at=utcnow() if deprecated else None,
    )


def test_normalize_predicate_collapses_to_snake_case() -> None:
    assert normalize_predicate("Is Employed By!") == "is_employed_by"
    assert normalize_predicate("  works-at ") == "works_at"
    assert normalize_predicate("???") == ""


def test_resolve_predicate_prefers_name_then_alias_and_skips_deprecated(
    db_session: Session, project: Project
) -> None:
    employed = _definition(project, "employed_by", aliases=["works at", "works_for"])
    advises = _definition(project, "advises", aliases=["consults for"])
    retired = _definition(project, "works_at", deprecated=True)
    db_session.add_all([employed, advises, retired])
    db_session.flush()
    definitions = [employed, advises, retired]

    direct = resolve_predicate(definitions, "Employed By")
    assert direct.outcome == "resolved"
    assert direct.type_name == "employed_by"

    # "works at" is a deprecated type's NAME but an active type's alias:
    # deprecated names never resolve, the alias wins.
    via_alias = resolve_predicate(definitions, "works at")
    assert via_alias.outcome == "resolved_via_alias"
    assert via_alias.type_name == "employed_by"

    unmapped = resolve_predicate(definitions, "testified against")
    assert unmapped.outcome == "unmapped"
    assert unmapped.normalized == "testified_against"
    assert unmapped.type_name is None


def test_resolve_predicate_ambiguous_alias_is_unmapped(
    db_session: Session, project: Project
) -> None:
    first = _definition(project, "employed_by", aliases=["staffed at"])
    second = _definition(project, "contracts_with", aliases=["Staffed At"])
    db_session.add_all([first, second])
    db_session.flush()

    result = resolve_predicate([first, second], "staffed at")

    assert result.outcome == "unmapped"


def test_identity_key_splits_on_discriminators_only() -> None:
    left, right = uuid.uuid4(), uuid.uuid4()

    def key(qualifiers: dict) -> str:
        return relationship_identity_key(
            type_name="employed_by",
            from_entity_id=left,
            to_entity_id=right,
            qualifiers=qualifiers,
            qualifier_discriminators=["start"],
        )

    episode_2019 = key({"start": "2019", "salary": "100k"})
    same_episode_enriched = key({"start": "2019", "salary": "120k", "title": "MD"})
    episode_2023 = key({"start": "2023"})
    undated = key({})

    assert episode_2019 == same_episode_enriched  # non-discriminators ignored
    assert episode_2019 != episode_2023  # discriminator splits identity
    assert undated not in (episode_2019, episode_2023)
    assert undated == key({"note": "irrelevant"})


def test_identity_key_preserves_json_types_and_avoids_delimiter_collisions():
    left, right = uuid.uuid4(), uuid.uuid4()

    def key(values):
        return relationship_identity_key(
            type_name="reported_fact",
            from_entity_id=left,
            to_entity_id=right,
            qualifiers=values,
            qualifier_discriminators=["a", "b"],
        )

    assert key({"a": "x|b=y", "b": "z"}) != key({"a": "x", "b": "y|b=z"})
    assert key({"a": 1}) != key({"a": "1"})
    assert key({"a": True}) != key({"a": 1})
    assert key({"a": {"x": 1, "y": 2}}) == key({"a": {"y": 2, "x": 1}})


def test_negation_conflict_detected_on_same_identity() -> None:
    left, right = uuid.uuid4(), uuid.uuid4()
    identity = "k1"
    incoming = EdgeAssertion(
        identity_key=identity,
        type_name="employed_by",
        from_entity_id=left,
        to_entity_id=right,
        polarity="negated",
    )
    existing = [
        EdgeAssertion(
            identity_key=identity,
            type_name="employed_by",
            from_entity_id=left,
            to_entity_id=right,
        )
    ]

    conflicts = detect_edge_conflicts(incoming, existing, cardinality="many_to_many")

    assert [c.kind for c in conflicts] == ["negation_conflict"]


def test_cardinality_conflict_only_on_constrained_endpoint() -> None:
    person, org_a, org_b = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    existing = [
        EdgeAssertion(
            identity_key="k-existing",
            type_name="employed_by",
            from_entity_id=person,
            to_entity_id=org_a,
        )
    ]
    second_employer = EdgeAssertion(
        identity_key="k-incoming",
        type_name="employed_by",
        from_entity_id=person,
        to_entity_id=org_b,
    )

    constrained = detect_edge_conflicts(second_employer, existing, cardinality="many_to_one")
    unconstrained = detect_edge_conflicts(second_employer, existing, cardinality="many_to_many")
    re_assertion = detect_edge_conflicts(
        EdgeAssertion(
            identity_key="k-existing",
            type_name="employed_by",
            from_entity_id=person,
            to_entity_id=org_a,
        ),
        existing,
        cardinality="many_to_one",
    )

    assert [c.kind for c in constrained] == ["cardinality_conflict"]
    assert unconstrained == []
    assert re_assertion == []  # same edge re-asserted is never a conflict
