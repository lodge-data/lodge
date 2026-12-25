"""An agent whose report is rejected is told everything it needs to fix it.

A document extraction operation failed on some documents as "its agent
never called report_operation_result". It had called it, one to five times,
and every call was refused: the schema check named one problem per call (a
quote over 25 words, as a raw regex, with no field path), the result said
``retryable: false``, and after a few rounds the agent ended the run with its
verified facts unreported. These tests pin the context that lets it finish:
every problem at once with its path and a word count, a rejection that says
what to do next, the same guidance from the runner, and a run error that says
what really happened.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlmodel import Session

from backend.core.agent.operation_result_tool import ReportOperationResultTool
from backend.models.knowledge.entity_type_definitions import STRATUM_WORLD, EntityTypeDefinition
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.knowledge.relationship_type_definitions import (
    CARDINALITY_MANY_TO_ONE,
    RelationshipTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations.agent_execution import execute_operation_agent_task
from backend.modules.ontology.operations.agent_invocation import _question
from backend.modules.ontology.operations.agent_result import (
    REPORTED_PARAMETERS_KEY,
    record_agent_operation_result,
)
from backend.modules.ontology.operations.effects_related_entities import (
    validate_reported_related_items,
)
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.run_validation import (
    _validate_parameters,
    parameter_problems,
)
from backend.tests.unit.agent.test_agent_task_effect_timing import _agent_run

pytestmark = pytest.mark.unit

_QUOTE = {
    "type": "string",
    "pattern": r"^\s*\S+(\s+\S+){0,24}\s*$",
    "description": "Verbatim passage from the document, 25 words or fewer",
}
_FACTS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "facts": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["fact_id", "quote", "page"],
                "properties": {
                    "fact_id": {"type": "string"},
                    "quote": _QUOTE,
                    "page": {
                        "type": ["integer", "null"],
                        "description": "PDF page, or null for a document without pages",
                    },
                },
            },
        },
        "summary": {"type": "string"},
    },
}
_LONG = " ".join(f"word{i}" for i in range(40))
_SHORT = "The total award value is approximately $299.4 million."


def _fact(fact_id: str, quote: str = _SHORT, **extra: Any) -> dict[str, Any]:
    return {"fact_id": fact_id, "quote": quote, "page": 2, **extra}


def test_every_problem_is_listed_with_its_field_path() -> None:
    facts = [
        _fact("a", _LONG),
        _fact("b"),
        {"fact_id": "c", "quote": _SHORT},
        _fact("d", _LONG + " more"),
    ]

    problems = parameter_problems(_FACTS_SCHEMA, {"facts": facts})

    assert len(problems) == 3
    assert problems[0].startswith("facts[0].quote: ")
    assert "(the value has 40 words, " in problems[0]
    assert "expected: Verbatim passage from the document, 25 words or fewer" in problems[0]
    assert problems[1].startswith("facts[2].page is missing; it is required even when it has")
    assert "give it as null" in problems[1]
    assert problems[2].startswith("facts[3].quote: ")
    assert "(the value has 41 words, " in problems[2]


def test_a_long_value_is_not_echoed_in_full() -> None:
    (problem,) = parameter_problems(_FACTS_SCHEMA, {"facts": [_fact("a", _LONG)]})

    assert _LONG not in problem
    assert "word0 word1" in problem


def test_one_refusal_names_every_problem() -> None:
    facts = [_fact("a", _LONG), _fact("b", _LONG)]

    with pytest.raises(OperationValidationError) as raised:
        _validate_parameters(_FACTS_SCHEMA, {"facts": facts})

    message = str(raised.value)
    assert message.startswith("invalid operation parameters, 2 problems: (1) facts[0].quote")
    assert "(2) facts[1].quote" in message


def test_a_single_problem_keeps_the_familiar_form() -> None:
    with pytest.raises(OperationValidationError) as raised:
        _validate_parameters(_FACTS_SCHEMA, {"facts": []})

    assert str(raised.value) == "invalid operation parameters: facts: [] should be non-empty"


def test_a_long_list_of_problems_is_capped_with_a_count() -> None:
    facts = [_fact(str(i), _LONG) for i in range(30)]

    with pytest.raises(OperationValidationError) as raised:
        _validate_parameters(_FACTS_SCHEMA, {"facts": facts})

    message = str(raised.value)
    assert message.startswith("invalid operation parameters, 30 problems: ")
    assert "(25) facts[24].quote" in message
    assert "(26)" not in message
    assert message.endswith(
        "; and 5 more not listed here, which the next check reports once these are fixed"
    )


def _related_operation_type() -> OntologyOperationTypeDefinition:
    return OntologyOperationTypeDefinition(
        name="extract_evidence",
        effect_schema={
            "version": 1,
            "effects": [
                {
                    "kind": "upsert_related_entities",
                    "parameter": "facts",
                    "entity_type": "evidence_fact",
                    "identity_field": "fact_id",
                    "canonical_name_field": "fact_id",
                    "relationship_type": "extracted_from",
                }
            ],
        },
    )


def test_a_duplicate_identity_is_refused_when_reported() -> None:
    """Checked only at apply time, it failed a finished run nobody could fix."""
    facts = [_fact("SRC|p2|the-total"), _fact("src|p2|THE-TOTAL")]

    with pytest.raises(OperationValidationError) as raised:
        validate_reported_related_items(_related_operation_type(), {"facts": facts})

    message = str(raised.value)
    assert "facts[1] duplicates identity 'src|p2|the-total'" in message
    assert "each item's fact_id must be unique" in message


def test_an_unreported_collection_is_not_checked() -> None:
    validate_reported_related_items(_related_operation_type(), {"summary": "partial"})


def _related_agent_run(session: Session, project: Project, actor_id, monkeypatch):
    session.add_all(
        [
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="evidence_fact",
                display_name="Evidence fact",
                stratum=STRATUM_WORLD,
                operational_config={},
            ),
            RelationshipTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="extracted_from",
                display_name="Extracted from",
                from_entity_type="evidence_fact",
                to_entity_type="agent_target",
                cardinality=CARDINALITY_MANY_TO_ONE,
                properties=[],
            ),
        ]
    )
    session.flush()
    return _agent_run(
        session,
        project,
        actor_id,
        monkeypatch,
        parameter_schema=_FACTS_SCHEMA,
        effect_schema={
            "version": 1,
            "effects": [
                {
                    **_related_operation_type().effect_schema["effects"][0],
                    "properties": {"quote": {"item_field": "quote"}},
                }
            ],
        },
    )


def test_the_agents_report_is_refused_on_a_duplicate_identity(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    operation, _target, run = _related_agent_run(db_session, project, admin_user.id, monkeypatch)

    with pytest.raises(OperationValidationError, match="duplicates identity"):
        record_agent_operation_result(
            db_session,
            run=run,
            operation_type=operation,
            values={"facts": [_fact("same"), _fact("same")]},
        )
    assert REPORTED_PARAMETERS_KEY not in (run.result or {})


def test_a_rejected_report_tells_the_agent_to_fix_everything_and_report_again(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    _operation, _target, run = _agent_run(
        db_session, project, admin_user.id, monkeypatch, parameter_schema=_FACTS_SCHEMA
    )

    def session_factory() -> Session:
        return Session(db_session.get_bind())

    tool = ReportOperationResultTool(session_factory, project.id, run_id=run.id)
    result = tool._execute_sync(
        {"facts": [_fact("a", _LONG), {"fact_id": "b", "quote": _SHORT}], "summary": "two"}
    )

    assert result["recorded"] is False
    assert result["error_kind"] == "invalid_args"
    assert "2 problems" in result["error"]
    assert "facts[0].quote" in result["error"]
    assert "facts[1].page is missing" in result["error"]
    assert "call report_operation_result again with the complete report" in result["next_step"]
    assert "fails unless a report is accepted" in result["next_step"]
    db_session.refresh(run)
    assert REPORTED_PARAMETERS_KEY not in (run.result or {})


def test_the_tool_description_says_a_rejection_must_be_corrected(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    _operation, _target, run = _agent_run(db_session, project, admin_user.id, monkeypatch)

    def session_factory() -> Session:
        return Session(db_session.get_bind())

    description = ReportOperationResultTool(session_factory, project.id, run_id=run.id).schema()[
        "description"
    ]

    assert "A rejected call records nothing" in description
    assert "fix all of them and call again with the complete report" in description
    assert "never end on a rejection" in description
    assert "If you established nothing, still call this tool" in description


def test_the_runner_tells_the_agent_how_the_run_ends(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    operation, target, run = _agent_run(db_session, project, admin_user.id, monkeypatch)

    for goal in ("Read the document and report its facts.", None):
        question = _question(operation, run, target, goal=goal)
        assert "How this run ends: call report_operation_result" in question
        assert "the run writes nothing and fails without one" in question
        assert "fix all of them and call again with the complete report" in question


def _rejected(error: str) -> list[dict[str, Any]]:
    call_id = f"call_{uuid.uuid4().hex[:8]}"
    return [
        {"type": "tool_start", "tool": "report_operation_result", "tool_call_id": call_id},
        {
            "type": "tool_result",
            "tool": "report_operation_result",
            "tool_call_id": call_id,
            "is_error": True,
            "result": {"error": error, "retryable": False, "error_kind": "invalid_args"},
        },
    ]


def test_a_run_whose_every_report_was_rejected_says_so(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    """Not "never called": that sent an investigation the wrong way."""
    _operation, target, run = _agent_run(db_session, project, admin_user.id, monkeypatch)
    target.properties = {"vendor_name": "Known already"}
    db_session.add(target)
    db_session.commit()
    events = _rejected("invalid operation parameters: first") + _rejected(
        "invalid operation parameters: facts[3].quote: too long"
    )

    def rejected_every_time(session, *, run, operation_type, sink):
        return {"final_text": "The report was not accepted.", "events": events}

    monkeypatch.setattr(
        "backend.modules.ontology.operations.agent_invocation.invoke_agent_task_for_operation",
        rejected_every_time,
    )
    execute_operation_agent_task(db_session, run_id=run.id)
    db_session.commit()
    db_session.refresh(run)
    db_session.refresh(target)

    assert run.status == "failed"
    assert "called report_operation_result 2 times and every call was rejected" in run.error
    assert "Last rejection: invalid operation parameters: facts[3].quote: too long." in run.error
    assert "never called" not in run.error
    assert target.properties == {"vendor_name": "Known already"}


def test_a_run_whose_agent_never_reported_still_says_so(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    _operation, _target, run = _agent_run(db_session, project, admin_user.id, monkeypatch)

    def silent(session, *, run, operation_type, sink):
        return {"final_text": "done", "events": [{"type": "text", "text": "done"}]}

    monkeypatch.setattr(
        "backend.modules.ontology.operations.agent_invocation.invoke_agent_task_for_operation",
        silent,
    )
    execute_operation_agent_task(db_session, run_id=run.id)
    db_session.commit()
    db_session.refresh(run)

    assert run.status == "failed"
    assert "never called report_operation_result" in run.error
