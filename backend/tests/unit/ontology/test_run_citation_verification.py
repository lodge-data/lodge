"""Operation runs record whether the document citations they carry hold.

Citations are recorded on ``run.result`` for the reviewer; they never block
approval or execution.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlmodel import Session

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.document_citations.run_citations import (
    CITATION_VERIFICATION_KEY,
    CITATION_VERIFICATION_SCHEMA,
    find_citation_items,
)
from backend.modules.ontology.operations import (
    create_operation_run,
    create_operation_type,
    update_operation_run_parameters,
)
from backend.modules.ontology.operations.agent_result import record_agent_operation_result
from backend.tests.support.alert_seed_helpers import operational_facility_type
from backend.tests.support.document_citation_fixtures import make_paged_document

pytestmark = pytest.mark.unit

_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "evidence": {"type": "array", "items": {"type": "object"}},
    },
}
ADMIN = BUILTIN_ROLE_CAPABILITIES["admin"]


def _operation(session: Session, project: Project, admin_user) -> tuple[Any, Entity]:
    operational_facility_type(session, project, name="cited_target")
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="cited_target",
        canonical_name="Board review",
        properties={},
    )
    session.add(target)
    session.flush()
    operation = create_operation_type(
        session,
        project=project,
        name="record_finding",
        display_name="Record finding",
        target_entity_type="cited_target",
        parameter_schema=_SCHEMA,
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="noop",
        actor_id=admin_user.id,
    )
    return operation, target


def test_find_citation_items_walks_objects_and_arrays() -> None:
    parameters = {
        "summary": "text",
        "evidence": [
            {"source_document_id": "a", "page": 1, "quote": "x"},
            {"note": {"source_document_id": "b", "chunk_index": 0, "quote": "y"}},
        ],
        "a/b": {"source_document_id": "c", "page": 2, "quote": "z"},
        "not_a_citation": {"source_document_id": "d"},
    }

    found = find_citation_items(parameters)

    assert [pointer for pointer, _ in found] == ["/evidence/0", "/evidence/1/note", "/a~1b"]


def test_run_records_per_citation_outcome_without_blocking_approval(
    db_session: Session, project: Project, admin_user
) -> None:
    paged = make_paged_document(db_session, project)
    operation, target = _operation(db_session, project, admin_user)
    evidence = [
        {"source_document_id": str(paged.id), "page": 2, "quote": "works at Acme Corp"},
        {"source_document_id": str(paged.id), "page": 1, "quote": "Beacon LLC hired Jane Roe"},
        {"source_document_id": str(paged.id), "chunk_index": 1, "quote": "general counsel"},
        {"source_document_id": str(uuid.uuid4()), "page": 1, "quote": "anything"},
        {"source_document_id": str(paged.id), "page": 0, "quote": "Acme"},
        {"source_document_id": str(paged.id), "quote": "no location"},
    ]

    run = create_operation_run(
        db_session,
        operation_type=operation,
        target_entity=target,
        parameters={"summary": "Jane is counsel", "evidence": evidence},
        actor_id=admin_user.id,
        proposed_by_kind="agent",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    db_session.commit()

    assert run.status == "pending_approval"
    recorded = run.result[CITATION_VERIFICATION_KEY]
    assert recorded["schema"] == CITATION_VERIFICATION_SCHEMA
    assert recorded["total"] == 6
    assert recorded["unchecked"] == 0
    assert recorded["all_verified"] is False
    statuses = [(item["path"], item["status"]) for item in recorded["items"]]
    assert statuses == [
        ("/evidence/0", "verified"),
        ("/evidence/1", "mismatch"),
        ("/evidence/2", "verified"),
        ("/evidence/3", "document_not_found"),
        ("/evidence/4", "invalid_citation"),
        ("/evidence/5", "invalid_citation"),
    ]
    assert recorded["counts"] == {
        "verified": 2,
        "mismatch": 1,
        "document_not_found": 1,
        "invalid_citation": 2,
    }
    first = recorded["items"][0]
    assert first["match"]["element_id"] == "p2-e1"
    assert "matched_text" not in first["match"]
    # A run does not search the rest of the document on a miss (bounded work).
    assert "found_on_pages" not in recorded["items"][1]


def test_a_document_in_another_project_is_not_found(
    db_session: Session, project: Project, admin_user
) -> None:
    other = Project(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        name="Other",
        description="",
        owner_id=admin_user.id,
    )
    db_session.add(other)
    db_session.commit()
    foreign = make_paged_document(db_session, other)
    operation, target = _operation(db_session, project, admin_user)

    run = create_operation_run(
        db_session,
        operation_type=operation,
        target_entity=target,
        parameters={
            "evidence": [{"source_document_id": str(foreign.id), "page": 1, "quote": "Acme Corp"}]
        },
        actor_id=admin_user.id,
        caller_capabilities=ADMIN,
    )

    item = run.result[CITATION_VERIFICATION_KEY]["items"][0]
    assert item["status"] == "document_not_found"
    assert item.get("match") is None


def test_editing_parameters_re_verifies_and_clears(
    db_session: Session, project: Project, admin_user
) -> None:
    paged = make_paged_document(db_session, project)
    operation, target = _operation(db_session, project, admin_user)
    run = create_operation_run(
        db_session,
        operation_type=operation,
        target_entity=target,
        parameters={
            "evidence": [
                {"source_document_id": str(paged.id), "page": 1, "quote": "Beacon LLC hired"}
            ]
        },
        actor_id=admin_user.id,
        proposed_by_kind="agent",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    db_session.commit()
    assert run.result[CITATION_VERIFICATION_KEY]["counts"] == {"mismatch": 1}

    update_operation_run_parameters(
        db_session,
        run=run,
        parameters={
            "evidence": [
                {"source_document_id": str(paged.id), "page": 3, "quote": "Beacon LLC hired"}
            ]
        },
        actor_id=admin_user.id,
        caller_capabilities=ADMIN,
    )
    assert run.result[CITATION_VERIFICATION_KEY]["all_verified"] is True

    update_operation_run_parameters(
        db_session,
        run=run,
        parameters={"evidence": []},
        actor_id=admin_user.id,
        caller_capabilities=ADMIN,
    )
    assert CITATION_VERIFICATION_KEY not in run.result


def test_agent_reported_citations_are_verified(
    db_session: Session, project: Project, admin_user
) -> None:
    paged = make_paged_document(db_session, project)
    operation, target = _operation(db_session, project, admin_user)
    run = create_operation_run(
        db_session,
        operation_type=operation,
        target_entity=target,
        actor_id=admin_user.id,
        caller_capabilities=ADMIN,
    )
    assert CITATION_VERIFICATION_KEY not in run.result
    run.status = "executing"
    db_session.flush()

    record_agent_operation_result(
        db_session,
        run=run,
        operation_type=operation,
        values={
            "summary": "Acme is in Springfield",
            "evidence": [
                {
                    "source_document_id": str(paged.id),
                    "page": 1,
                    "quote": "Acme Corp is headquartered in Springfield.",
                }
            ],
        },
    )

    recorded = run.result[CITATION_VERIFICATION_KEY]
    assert recorded["all_verified"] is True
    assert recorded["items"][0]["match"]["element_id"] == "p1-e0"


def _propose(session: Session, operation, target, evidence: list, *, actor_id, capabilities):
    return create_operation_run(
        session,
        operation_type=operation,
        target_entity=target,
        parameters={"evidence": evidence},
        actor_id=actor_id,
        caller_capabilities=capabilities,
    )


def test_citations_past_the_count_budget_are_recorded_not_dropped(
    db_session: Session, project: Project, admin_user, monkeypatch: pytest.MonkeyPatch
) -> None:
    import backend.modules.document_citations.run_citations as run_citations

    monkeypatch.setattr(run_citations, "MAX_CHECKED_CITATIONS", 2)
    paged = make_paged_document(db_session, project)
    operation, target = _operation(db_session, project, admin_user)
    cite = {"source_document_id": str(paged.id), "page": 1}
    evidence = [
        {**cite, "quote": "Acme Corp"},
        # The same citation again is answered from the batch memo, not re-checked.
        {**cite, "quote": "Acme  Corp"},
        {**cite, "quote": "Springfield"},
        {**cite, "quote": "The board met"},
    ]

    run = _propose(
        db_session, operation, target, evidence, actor_id=admin_user.id, capabilities=ADMIN
    )

    recorded = run.result[CITATION_VERIFICATION_KEY]
    assert [item["status"] for item in recorded["items"]] == [
        "verified",
        "verified",
        "verified",
        "budget_exhausted",
    ]
    assert recorded["unchecked"] == 1
    assert recorded["all_verified"] is False
    assert "at most 2 citations" in recorded["items"][3]["detail"]


def test_citations_past_the_text_budget_are_budget_exhausted(
    db_session: Session, project: Project, admin_user, monkeypatch: pytest.MonkeyPatch
) -> None:
    import backend.modules.document_citations.run_citations as run_citations

    monkeypatch.setattr(run_citations, "RUN_TEXT_CHAR_BUDGET", 10)
    paged = make_paged_document(db_session, project)
    operation, target = _operation(db_session, project, admin_user)
    evidence = [
        {"source_document_id": str(paged.id), "page": 1, "quote": "Acme Corp"},
        {"source_document_id": str(paged.id), "page": 2, "quote": "general counsel"},
    ]

    run = _propose(
        db_session, operation, target, evidence, actor_id=admin_user.id, capabilities=ADMIN
    )

    statuses = [item["status"] for item in run.result[CITATION_VERIFICATION_KEY]["items"]]
    assert statuses == ["verified", "budget_exhausted"]


def test_consent_revoked_document_is_not_found(
    db_session: Session, project: Project, admin_user
) -> None:
    from backend.modules.compliance.consent import record_consent, revoke_consent

    paged = make_paged_document(db_session, project)
    consent = record_consent(db_session, paged.id, basis="subject consent")
    revoke_consent(db_session, paged.id, consent.id, reason="withdrawn")
    db_session.commit()
    operation, target = _operation(db_session, project, admin_user)

    run = _propose(
        db_session,
        operation,
        target,
        [{"source_document_id": str(paged.id), "page": 1, "quote": "Acme Corp"}],
        actor_id=admin_user.id,
        capabilities=ADMIN,
    )

    item = run.result[CITATION_VERIFICATION_KEY]["items"][0]
    assert item["status"] == "document_not_found"


@pytest.mark.parametrize("actor", ["none", "no_content"])
def test_caller_without_content_access_gets_not_verified(
    db_session: Session, project: Project, admin_user, actor: str
) -> None:
    paged = make_paged_document(db_session, project)
    operation, target = _operation(db_session, project, admin_user)
    metadata_only = frozenset(
        cap for cap in BUILTIN_ROLE_CAPABILITIES["editor"] if cap != "asset.read.content"
    )

    run = _propose(
        db_session,
        operation,
        target,
        [{"source_document_id": str(paged.id), "page": 1, "quote": "Acme Corp"}],
        actor_id=None if actor == "none" else admin_user.id,
        capabilities=BUILTIN_ROLE_CAPABILITIES["editor"] if actor == "none" else metadata_only,
    )

    recorded = run.result[CITATION_VERIFICATION_KEY]
    item = recorded["items"][0]
    assert item["status"] == "not_verified"
    assert item["reason"] == "no_content_access"
    assert "match" not in item
    assert recorded["unchecked"] == 1
