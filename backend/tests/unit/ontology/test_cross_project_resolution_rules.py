"""Request shape, outcome mapping and merge refusal of cross-project resolution."""

from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

from backend.api.admin_entity.resolution_run_requests import EntityResolutionRunCreate
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_PROPOSED,
    RESOLUTION_DECISION_REJECTED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution_constants import (
    CROSS_PROJECT_LINK_SOURCE_KIND,
    RESOLUTION_CANDIDATE_CANNOT_LINK,
    RESOLUTION_CANDIDATE_LINK,
    RESOLUTION_CANDIDATE_REVIEW,
)
from backend.modules.ontology.cross_project_resolution.decision_guard import refuse_merge
from backend.modules.ontology.cross_project_resolution.execution import _action
from backend.modules.ontology.identity_resolution.outcomes import (
    DISTINCT,
    INSUFFICIENT_CONTEXT,
    SAME_ENTITY,
    SPECIALIZATION_LEFT_TO_RIGHT,
)
from backend.modules.ontology.resolution.decision_adjudication_batch import (
    _validate_proposed_decisions,
)
from backend.modules.ontology.resolution.decision_errors import InvalidResolutionDecisionError
from backend.modules.ontology.resolution.decision_repair import (
    _validate_restorable_decision_without_io,
)


def _decision(source_kind: str, status: str) -> EntityResolutionDecision:
    return EntityResolutionDecision(
        project_id=uuid.uuid4(),
        entity_type_name="person",
        pair_key="a:b",
        source_entity_id=uuid.uuid4(),
        candidate_entity_id=uuid.uuid4(),
        source_kind=source_kind,
        status=status,
        protected=True,
        resolved_outcome="same_entity",
    )


def test_the_target_project_and_link_type_go_together() -> None:
    project = uuid.uuid4()
    with pytest.raises(ValidationError, match="go together"):
        EntityResolutionRunCreate(project_id=project, target_project_id=uuid.uuid4())
    with pytest.raises(ValidationError, match="go together"):
        EntityResolutionRunCreate(project_id=project, link_relationship_type="same_person_as")
    with pytest.raises(ValidationError, match="cannot restart"):
        EntityResolutionRunCreate(
            project_id=project,
            target_project_id=uuid.uuid4(),
            link_relationship_type="same_person_as",
            restart_project_from_source=True,
            restart_confirmation="RESET_ALL_PROJECT_RESOLUTION_STATE",
        )
    body = EntityResolutionRunCreate(
        project_id=project, target_project_id=uuid.uuid4(), link_relationship_type="x"
    )
    assert body.link_relationship_type == "x"


@pytest.mark.parametrize(
    ("outcome", "apply_links", "action"),
    [
        (SAME_ENTITY, True, RESOLUTION_CANDIDATE_LINK),
        (SAME_ENTITY, False, RESOLUTION_CANDIDATE_REVIEW),
        (DISTINCT, True, RESOLUTION_CANDIDATE_CANNOT_LINK),
        (INSUFFICIENT_CONTEXT, True, RESOLUTION_CANDIDATE_REVIEW),
        (SPECIALIZATION_LEFT_TO_RIGHT, True, RESOLUTION_CANDIDATE_REVIEW),
    ],
)
def test_only_a_same_entity_verdict_links_and_never_merges(
    outcome: str, apply_links: bool, action: str
) -> None:
    assert _action(outcome, apply_links=apply_links) == action


def test_every_merge_path_refuses_a_cross_project_decision() -> None:
    proposed = _decision(CROSS_PROJECT_LINK_SOURCE_KIND, RESOLUTION_DECISION_PROPOSED)
    linked = _decision(CROSS_PROJECT_LINK_SOURCE_KIND, RESOLUTION_DECISION_REJECTED)

    with pytest.raises(InvalidResolutionDecisionError, match="linked, never merged"):
        refuse_merge(proposed)
    with pytest.raises(InvalidResolutionDecisionError, match="linked, never merged"):
        _validate_proposed_decisions([proposed])
    with pytest.raises(InvalidResolutionDecisionError, match="linked, never merged"):
        _validate_restorable_decision_without_io(decision=linked, has_physical_merge=False)


def test_an_ordinary_decision_passes_the_guard() -> None:
    refuse_merge(_decision("name_trigram", RESOLUTION_DECISION_PROPOSED))
    _validate_proposed_decisions([_decision("name_trigram", RESOLUTION_DECISION_PROPOSED)])
