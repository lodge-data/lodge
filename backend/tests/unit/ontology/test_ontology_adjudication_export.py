"""Adjudication exporter: LLM verdicts become labeled training pairs."""

from __future__ import annotations

from typing import Any

from sqlmodel import Session

from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.adjudication import ADJUDICATION_KEY
from backend.scripts.ontology.ontology_adjudication_export import adjudication_pair_rows
from backend.tests.unit.ontology.ontology_resolution_test_helpers import (
    make_entity,
    make_review_candidate,
)


def _verdict_record(verdict: str, *, state: str = "complete") -> dict[str, Any]:
    return {
        "prompt_version": "adj-v1",
        "provider": "openai-compatible",
        "model": "fake-model",
        "adjudicated_at": "2026-06-14T00:00:00+00:00",
        "verdict": verdict,
        "rationale": "decisive evidence",
        "state": state,
    }


def test_merge_and_distinct_verdicts_export_as_labeled_pairs(
    db_session: Session, project: Project
) -> None:
    keeper = make_entity(db_session, project, "Mark Millbrook, M.D.", role="physician")
    pseudonym = make_entity(db_session, project, "Dr. M")
    make_review_candidate(
        db_session, project, keeper, pseudonym, adjudication=_verdict_record("merge")
    )
    left = make_entity(db_session, project, "Acme Health")
    right = make_entity(db_session, project, "Acme Holdings")
    make_review_candidate(
        db_session, project, left, right, adjudication=_verdict_record("distinct")
    )

    rows = list(adjudication_pair_rows(db_session, project_id=project.id))

    by_label = {r["label"]: r for r in rows}
    assert set(by_label) == {"merge", "distinct"}
    merge_row = by_label["merge"]
    assert {merge_row["left"]["canonical_name"], merge_row["right"]["canonical_name"]} == {
        "Mark Millbrook, M.D.",
        "Dr. M",
    }
    # Snapshot carries the fields render_snapshot/entity_key need for training.
    assert merge_row["left"]["properties"] == {"role": "physician"}
    assert merge_row["left"]["id"] and merge_row["entity_type"] == "person"
    assert merge_row["provenance"]["label_source"] == "llm_adjudication"
    assert merge_row["provenance"]["model"] == "fake-model"
    # Scorer evidence rides along, but the adjudication record is not nested back in.
    assert merge_row["evidence"]["scorer"] == {"name_similarity": "0.62"}
    assert ADJUDICATION_KEY not in merge_row["evidence"]["scorer"]


def test_unsure_failed_and_unadjudicated_candidates_are_skipped(
    db_session: Session, project: Project
) -> None:
    a1, a2 = make_entity(db_session, project, "A one"), make_entity(db_session, project, "A two")
    make_review_candidate(db_session, project, a1, a2, adjudication=_verdict_record("unsure"))
    b1, b2 = make_entity(db_session, project, "B one"), make_entity(db_session, project, "B two")
    make_review_candidate(
        db_session, project, b1, b2, adjudication=_verdict_record("merge", state="failed")
    )
    c1, c2 = make_entity(db_session, project, "C one"), make_entity(db_session, project, "C two")
    make_review_candidate(db_session, project, c1, c2, adjudication=None)

    assert list(adjudication_pair_rows(db_session, project_id=project.id)) == []


def test_decided_pairs_are_left_to_the_decision_exporter(
    db_session: Session, project: Project
) -> None:
    """A merge verdict on an already-accepted decision is not double-counted."""

    keeper = make_entity(db_session, project, "Jane Doe")
    dup = make_entity(db_session, project, "J. Doe")
    make_review_candidate(
        db_session,
        project,
        keeper,
        dup,
        adjudication=_verdict_record("merge"),
        decision_status=RESOLUTION_DECISION_ACCEPTED,
    )

    assert list(adjudication_pair_rows(db_session, project_id=project.id)) == []
