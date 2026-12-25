"""LLM adjudication of review candidates and gold bootstrap."""

from __future__ import annotations

import json
from types import SimpleNamespace

from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.adjudication import (
    ADJUDICATION_KEY,
    ADJUDICATION_PROMPT_VERSION,
    adjudicate_review_candidates,
    parse_adjudication_response,
)
from backend.tests.unit.ontology.ontology_resolution_test_helpers import (
    make_entity as _entity,
)
from backend.tests.unit.ontology.ontology_resolution_test_helpers import (
    make_review_candidate as _review_candidate,
)


class _FakeClient:
    def __init__(self, content: str | Exception):
        self._content = content
        self.requests: list[dict] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.requests.append(kwargs)
        if isinstance(self._content, Exception):
            raise self._content
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=self._content))]
        )


def test_adjudication_attaches_verdict_without_touching_action(
    db_session: Session, project: Project
) -> None:
    keeper = _entity(db_session, project, "Mark Millbrook, M.D.")
    pseudonym = _entity(db_session, project, "Dr. M")
    candidate = _review_candidate(db_session, project, keeper, pseudonym)
    client = _FakeClient(
        json.dumps({"verdict": "merge", "rationale": "same person, title variant"})
    )

    stats = adjudicate_review_candidates(
        db_session,
        client,
        model="fake-model",
        provider="openai-compatible",
        project_id=project.id,
    )

    assert stats == {
        "considered": 1,
        "adjudicated": 1,
        "skipped": 0,
        "failed": 0,
        "stopped_early": 0,
    }
    db_session.refresh(candidate)
    record = candidate.evidence[ADJUDICATION_KEY]
    assert record["verdict"] == "merge"
    assert record["state"] == "complete"
    assert record["prompt_version"] == ADJUDICATION_PROMPT_VERSION
    assert candidate.action == "review"  # verdicts never merge by themselves
    sent = client.requests[0]["messages"][1]["content"]
    assert "Mark Millbrook, M.D." in sent and "Dr. M" in sent

    # Re-run: already-adjudicated candidates are skipped, not re-billed.
    stats = adjudicate_review_candidates(
        db_session,
        client,
        model="fake-model",
        provider="openai-compatible",
        project_id=project.id,
    )
    assert stats["skipped"] == 1 and stats["adjudicated"] == 0


def test_adjudication_failure_is_categorical(db_session: Session, project: Project) -> None:
    a = _entity(db_session, project, "Acme Health")
    b = _entity(db_session, project, "Acme Holdings")
    candidate = _review_candidate(db_session, project, a, b)
    client = _FakeClient(RuntimeError("connection reset"))

    stats = adjudicate_review_candidates(
        db_session,
        client,
        model="fake-model",
        provider="openai-compatible",
        project_id=project.id,
    )

    assert stats["failed"] == 1
    db_session.refresh(candidate)
    record = candidate.evidence[ADJUDICATION_KEY]
    assert record["state"] == "failed"
    assert "connection reset" in record["error"]
    assert candidate.action == "review"


def test_parse_adjudication_response_rejects_unknown_verdicts() -> None:
    import pytest

    assert parse_adjudication_response(
        '```json\n{"verdict": "DISTINCT", "rationale": "different orgs"}\n```'
    ) == {"verdict": "distinct", "rationale": "different orgs"}
    with pytest.raises(ValueError, match="unknown adjudication verdict"):
        parse_adjudication_response('{"verdict": "maybe"}')


def test_gold_bootstrap_emits_review_stamped_rows() -> None:
    from backend.modules.ontology.foundry.records import DocumentExtraction
    from backend.scripts.ontology.ontology_gold_bootstrap import bootstrap_gold_rows

    extraction = DocumentExtraction.model_validate(
        {
            "document_id": "doc-1",
            "records": [
                {
                    "record_id": "r1",
                    "canonical_name": "Jasper Welby",
                    "entity_type": "person",
                    "aliases": ["J. Welby"],
                }
            ],
            "extractor": {"provider": "test"},
        }
    )
    client = _FakeClient(
        json.dumps(
            {
                "entities": [
                    {
                        "name": "Jasper Welby",
                        "aliases": ["J. Welby", "the recruit"],
                        "type": "person",
                    }
                ],
                "relations": [],
            }
        )
    )

    rows, failures = bootstrap_gold_rows(
        client,
        model="fake-model",
        provider="openai-compatible",
        documents=[{"id": "doc-1", "text": "Jasper Welby, the recruit, ..."}],
        extractions_by_id={"doc-1": extraction},
    )

    assert failures == 0
    assert rows[0]["document_id"] == "doc-1"
    assert rows[0]["review_state"] == "teacher_proposed"
    assert rows[0]["entities"][0]["aliases"] == ["J. Welby", "the recruit"]
    draft_sent = client.requests[0]["messages"][1]["content"]
    assert "Machine draft" in draft_sent and "Jasper Welby" in draft_sent


def test_consecutive_failures_stop_the_run_early(db_session: Session, project: Project) -> None:
    """A systemic provider failure (quota wall, dead endpoint) halts the
    run instead of burning through the remaining queue."""

    for index in range(6):
        source = _entity(db_session, project, f"Mark Millbrook {index}")
        other = _entity(db_session, project, f"Dr. M {index}")
        _review_candidate(db_session, project, source, other)

    client = _FakeClient(RuntimeError("429 Too Many Requests"))
    stats = adjudicate_review_candidates(
        db_session,
        client,
        model="m",
        provider="test",
        project_id=project.id,
        limit=50,
        failure_stop=3,
    )

    assert stats["stopped_early"] == 1
    assert stats["failed"] == 3  # stopped at the streak, not the full queue
