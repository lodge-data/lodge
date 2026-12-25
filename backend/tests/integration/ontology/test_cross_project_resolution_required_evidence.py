"""Cross-project identity keeps the required-field rules of the source contract."""

import pytest

from backend.models.knowledge.identity_resolution_constants import RESOLUTION_RUN_COMPLETED
from backend.tests.integration.ontology.test_cross_project_resolution import (
    _decisions,
    _execute,
    _links,
    _run,
)
from backend.tests.integration.ontology.test_cross_project_resolution import (
    pair as pair,
)

pytestmark = pytest.mark.integration


def test_contradictory_and_missing_values_cannot_link_even_with_matching_names(
    db_session, session_factory, pair
):
    pair.contract.cannot_link_rules = [
        {
            "kind": "conflicting_property",
            "path": "state",
            "required": True,
            "normalization": "text",
            "value_aliases": {"TX": "Texas"},
        }
    ]
    for entity, state in [
        (pair.io["Ana Ruiz"], "TX"),
        (pair.roster["Ana Ruiz"], "Texas"),
        (pair.io["Cara Diaz"], "Texas"),
        (pair.roster["Cara Diaz"], "Ohio"),
    ]:
        entity.properties = {"state": state}
    db_session.commit()
    run = _execute(db_session, _run(db_session, pair), session_factory)
    assert run.status == RESOLUTION_RUN_COMPLETED, run.error_text
    assert _links(db_session) == {(pair.io["Ana Ruiz"].id, pair.roster["Ana Ruiz"].id)}
    decisions = _decisions(db_session, pair)
    assert decisions["Ben Cole"].predicted_outcome == "insufficient_context"
    assert decisions["Ben Cole"].prediction_metadata["backend"] == "contract"


def test_cross_project_identity_honors_the_contract_auto_merge_floor(
    db_session, session_factory, pair
):
    pair.contract.metadata_json = {
        **(pair.contract.metadata_json or {}),
        "learned_scorer_auto_merge_min_confidence": 0.99,
    }
    db_session.commit()
    run = _execute(db_session, _run(db_session, pair), session_factory)
    assert run.status == RESOLUTION_RUN_COMPLETED, run.error_text
    assert not _links(db_session)
    assert _decisions(db_session, pair)["Ana Ruiz"].status == "proposed"


def test_empty_target_directory_reports_both_record_counts(db_session, session_factory, pair):
    from backend.models.base import utcnow

    for entity in pair.roster.values():
        entity.archived_at = utcnow()
    db_session.commit()
    run = _execute(db_session, _run(db_session, pair), session_factory)
    assert run.status == RESOLUTION_RUN_COMPLETED, run.error_text
    assert run.counts["source_records"] == len(pair.io)
    assert run.counts["target_records"] == 0
    assert run.counts["blocked_pairs"] == 0
