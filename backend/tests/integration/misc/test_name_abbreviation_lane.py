"""One-word names meet the full names they may stand for, so a person can decide."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.candidates.name_abbreviation_lane import (
    name_abbreviation_pairs,
    validate_name_abbreviation_settings,
)
from backend.modules.ontology.identity_resolution.contracts_blocking import (
    validate_blocking_config,
)
from backend.modules.ontology.identity_resolution.type_scope import candidate_type_scope
from backend.modules.ontology.identity_resolution.types import InvalidResolutionContractError

pytestmark = pytest.mark.integration


def _entity(project: Project, name: str, *, entity_type: str = "staff_member") -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        aliases=[],
        properties={},
        mention_count=1,
    )


def _pairs(session: Session, project: Project, *, top_k: int = 5) -> set[frozenset[str]]:
    scope = candidate_type_scope(
        session, tenant_id=project.tenant_id, project_id=project.id, entity_type="staff_member"
    )
    result = name_abbreviation_pairs(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        scope=scope,
        top_k=top_k,
    )
    return {frozenset(key.split(":")) for key in result.pair_keys}


def _ids(*entities: Entity) -> frozenset[str]:
    return frozenset(str(entity.id) for entity in entities)


def test_a_one_word_name_meets_the_full_names_it_may_stand_for(
    db_session: Session, project: Project
) -> None:
    lena = _entity(project, "Lena Morrow")
    lena_middle = _entity(project, "Lena J. Morrow")
    lm = _entity(project, "LM")
    william = _entity(project, "William Abbott")
    will = _entity(project, "Will")
    adrian = _entity(project, "Adrian Holloway")
    adrian_label = _entity(project, "Adrian")
    jonas = _entity(project, "Jonas Tilley")
    jt = _entity(project, "JT")
    theo = _entity(project, "Theo Harlan")
    jo = _entity(project, "Jo")
    joanna = _entity(project, "Joanna Ruiz")
    other_type = _entity(project, "Lena Morrow", entity_type="athlete")
    archived = _entity(project, "Lucy Mercer")
    archived.archived_at = datetime.now(timezone.utc)
    db_session.add_all(
        [
            lena,
            lena_middle,
            lm,
            william,
            will,
            adrian,
            adrian_label,
            jonas,
            jt,
            theo,
            jo,
            joanna,
            other_type,
            archived,
        ]
    )
    db_session.commit()

    pairs = _pairs(db_session, project)

    assert _ids(lm, lena) in pairs  # every initial
    assert _ids(lm, lena_middle) in pairs  # first and last initials
    assert _ids(jt, jonas) in pairs
    assert _ids(will, william) in pairs  # a prefix of the first word
    assert _ids(adrian_label, adrian) in pairs  # the first word itself
    assert _ids(lm, theo) not in pairs
    assert _ids(jo, joanna) not in pairs  # two letters never match by prefix
    every_id = {member for pair in pairs for member in pair}
    assert str(other_type.id) not in every_id
    assert str(archived.id) not in every_id
    # Full names are only ever partners of a one-word name, never of each other.
    assert _ids(lena, lena_middle) not in pairs


def test_each_one_word_name_keeps_its_closest_partners_first(
    db_session: Session, project: Project
) -> None:
    will = _entity(project, "Will")
    exact = _entity(project, "Will Smith")
    longer = [_entity(project, f"William Number{i}") for i in range(4)]
    db_session.add_all([will, exact, *longer])
    db_session.commit()

    nearest = _pairs(db_session, project, top_k=1)

    assert nearest == {_ids(will, exact)}
    assert len(_pairs(db_session, project, top_k=5)) == 5


def test_top_k_is_validated_with_the_contract() -> None:
    validate_name_abbreviation_settings({"name_abbreviation_top_k": 10})
    validate_blocking_config(
        {"blocking_rules": ["name_trigram", "name_abbreviation"], "name_abbreviation_top_k": 3}
    )
    for bad in (0, 51, True, "5"):
        with pytest.raises(InvalidResolutionContractError, match="name_abbreviation_top_k"):
            validate_blocking_config(
                {"blocking_rules": ["name_abbreviation"], "name_abbreviation_top_k": bad}
            )
