"""The agent can read the review band and the diagnostics behind a run.

Resolution's most important output is the set of pairs it proposed and the
reasons a run merged nothing. Both were invisible to the product agent: the run
list strips ``metadata_json``, and there was no decision read at all.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import func
from sqlmodel import Session, select

from backend.core.agent.ontology_workspace import QueryOntologyWorkspaceTool
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.models.knowledge.identity_resolution import (
    EntityResolutionCandidate,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.permissions import add_member
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.core.agent.workspace_build_tool_test_helpers import auth_user
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    owner_role,
    restrict_entity,
)
from backend.tests.unit.ontology.ontology_resolution_test_helpers import (
    make_entity,
    make_review_candidate,
)

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("acting_admin")]


def _run(coro):
    return asyncio.run(coro)


def _query_tool(session_factory, project: Project, user: User) -> QueryOntologyWorkspaceTool:
    return QueryOntologyWorkspaceTool(
        session_factory,
        project.id,
        user_id=user.id,
        auth_user=auth_user(user),
    )


def _proposed_pair(
    db_session: Session,
    project: Project,
    left: str,
    right: str,
    *,
    entity_type: str = "person",
    predicted_outcome: str = "same_entity",
    predicted_confidence: float = 0.91,
) -> tuple[Entity, Entity, EntityResolutionDecision]:
    source = make_entity(db_session, project, left, entity_type=entity_type)
    other = make_entity(db_session, project, right, entity_type=entity_type)
    candidate = make_review_candidate(db_session, project, source, other)
    decision = db_session.get(EntityResolutionDecision, candidate.decision_id)
    assert decision is not None
    decision.predicted_outcome = predicted_outcome
    decision.predicted_confidence = predicted_confidence
    db_session.add(decision)
    db_session.commit()
    return source, other, decision


def _resolution_run(
    db_session: Session,
    project: Project,
    *,
    counts: dict,
    metadata_json: dict,
) -> EntityResolutionRun:
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
    )
    db_session.add(contract)
    db_session.flush()
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name="organization",
        status="completed",
        counts=counts,
        metadata_json=metadata_json,
    )
    db_session.add(run)
    db_session.commit()
    db_session.refresh(run)
    return run


def test_list_resolution_decisions_reads_the_open_review_band(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    _proposed_pair(db_session, project, "Ada Lovelace", "A. Lovelace")
    tool = _query_tool(session_factory, project, admin_user)

    result = _run(tool.execute({"action": "list_resolution_decisions"}))

    assert result["status"] == "proposed"
    assert result["row_count"] == 1
    row = result["rows"][0]
    assert {row["source_entity"]["name"], row["candidate_entity"]["name"]} == {
        "Ada Lovelace",
        "A. Lovelace",
    }
    assert row["predicted_outcome"] == "same_entity"
    assert row["predicted_confidence"] == pytest.approx(0.91)
    assert row["status"] == "proposed"
    assert row["entity_type_name"] == "person"
    assert uuid.UUID(row["id"])
    assert row["pair_key"]
    # The candidate join comes from the same read model the review route uses.
    assert row["candidate"]["action"] == "review"
    assert row["candidate"]["score"] == pytest.approx(0.7)
    # Both snapshots are readable, not just the names.
    assert row["source_entity_snapshot"]["canonical_name"] in {"Ada Lovelace", "A. Lovelace"}


def test_list_resolution_decisions_filters_by_entity_type_and_status(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    _proposed_pair(db_session, project, "Ada Lovelace", "A. Lovelace")
    _proposed_pair(
        db_session,
        project,
        "Analytical Engine Co",
        "Analytical Engine Company",
        entity_type="organization",
    )
    tool = _query_tool(session_factory, project, admin_user)

    people = _run(
        tool.execute({"action": "list_resolution_decisions", "entity_type_name": "person"})
    )
    assert [row["entity_type_name"] for row in people["rows"]] == ["person"]
    assert people["entity_type_name"] == "person"

    accepted = _run(tool.execute({"action": "list_resolution_decisions", "status": "accepted"}))
    assert accepted["rows"] == []

    bad_status = _run(tool.execute({"action": "list_resolution_decisions", "status": "open"}))
    assert "status must be one of" in bad_status["error"]


def test_list_resolution_decisions_pages_without_repeating_pairs(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    _proposed_pair(db_session, project, "Ada Lovelace", "A. Lovelace")
    _proposed_pair(db_session, project, "Grace Hopper", "G. Hopper")
    tool = _query_tool(session_factory, project, admin_user)

    first = _run(tool.execute({"action": "list_resolution_decisions", "limit": 1}))
    second = _run(
        tool.execute(
            {
                "action": "list_resolution_decisions",
                "limit": 1,
                "offset": first["next_offset"],
            }
        )
    )

    assert first["has_more"] is True
    assert second["has_more"] is False
    assert first["rows"][0]["id"] != second["rows"][0]["id"]
    # The paging handle the loop would hand back must carry the filters.
    carry = tool.paged_collections()["rows"].carry_params
    assert {"action", "status", "entity_type_name"} <= set(carry)

    over_cap = _run(tool.execute({"action": "list_resolution_decisions", "limit": 101}))
    assert over_cap["error"] == "limit must be an integer between 1 and 100"


def test_list_resolution_decisions_drops_a_pair_whose_entity_is_archived(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    """The live-endpoint join belongs to the shared read model, not to the route."""

    source, _other, _decision = _proposed_pair(db_session, project, "Ada Lovelace", "A. Lovelace")
    tool = _query_tool(session_factory, project, admin_user)
    assert _run(tool.execute({"action": "list_resolution_decisions"}))["row_count"] == 1

    source.archived_at = utcnow()
    db_session.add(source)
    db_session.commit()

    assert _run(tool.execute({"action": "list_resolution_decisions"}))["row_count"] == 0


def test_list_resolution_decisions_refuses_a_non_member(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
) -> None:
    _proposed_pair(db_session, project, "Ada Lovelace", "A. Lovelace")
    tool = _query_tool(session_factory, project, normal_user)

    refused = _run(tool.execute({"action": "list_resolution_decisions"}))
    assert "permission to read Data Map" in refused["error"]

    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    db_session.commit()
    assert _run(tool.execute({"action": "list_resolution_decisions"}))["row_count"] == 1


def test_list_resolution_decisions_never_leaves_the_project(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    other_project = Project(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        name="Neighbour",
        owner_id=admin_user.id,
    )
    db_session.add(other_project)
    db_session.commit()
    _proposed_pair(db_session, other_project, "Ada Lovelace", "A. Lovelace")
    tool = _query_tool(session_factory, project, admin_user)

    assert _run(tool.execute({"action": "list_resolution_decisions"}))["rows"] == []


def test_get_resolution_run_detail_surfaces_the_two_silent_failures(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    run = _resolution_run(
        db_session,
        project,
        counts={
            "entities_scanned": 400,
            "auto_merge": 0,
            "activation_gate_blocked": True,
            "activation_gate_status": "blocked",
            "embedding_ann_blind_entities": 37,
        },
        metadata_json={
            "candidate_summary": {
                "hard_identifier": {"pairs": 12},
                "probabilistic": {"oversized_blocks": 3, "candidate_pairs_truncated": True},
            },
            "activation_gate": {"status": "blocked", "reasons": ["precision_floor"]},
            "resolution_stage_timings_sec": {"candidates": 1.5},
            "scoring_backend": "probabilistic",
            "resolution_cycle": {
                "state": "incomplete",
                "converged": False,
                "complete": False,
                "passes": [
                    {"pass_number": 1, "auto_merges": 0, "activation_gate_blocked": True},
                    {"pass_number": 2, "auto_merges": 0, "review": 4},
                ],
            },
        },
    )
    tool = _query_tool(session_factory, project, admin_user)

    detail = _run(tool.execute({"action": "get_resolution_run_detail", "run_id": str(run.id)}))

    assert detail["id"] == str(run.id)
    assert detail["status"] == "completed"
    assert detail["counts"]["entities_scanned"] == 400
    assert detail["progress"] == {}
    # A completed run that merged nothing has to say so where a reader looks.
    assert detail["activation_gate_blocked"] is True
    assert detail["activation_gate_status"] == "blocked"
    assert detail["embedding_ann_blind_entities"] == 37
    assert len(detail["warnings"]) == 2
    assert any("activation gate blocked" in text for text in detail["warnings"])
    assert any("37 entities" in text for text in detail["warnings"])

    diagnostics = detail["diagnostics"]
    assert diagnostics["candidate_summary"]["hard_identifier"] == {"pairs": 12}
    # The per-lane recall signals the resolution skill tells a reader to check.
    assert diagnostics["candidate_summary"]["probabilistic"]["oversized_blocks"] == 3
    assert diagnostics["candidate_summary"]["probabilistic"]["candidate_pairs_truncated"] is True
    assert diagnostics["activation_gate"]["reasons"] == ["precision_floor"]
    assert diagnostics["resolution_stage_timings_sec"] == {"candidates": 1.5}
    assert diagnostics["resolution_cycle"]["pass_count"] == 2
    assert diagnostics["resolution_cycle"]["passes"][0]["activation_gate_blocked"] is True
    assert diagnostics["resolution_cycle"]["state"] == "incomplete"
    # The bounded subset is the point; the rest of metadata_json stays out.
    assert "scoring_backend" not in diagnostics
    assert detail["diagnostics_bounded"] is True


def test_get_resolution_run_detail_names_everything_it_leaves_out(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    """A shortened diagnostic must not read like a small one."""

    run = _resolution_run(
        db_session,
        project,
        counts={"activation_gate_blocked": False},
        metadata_json={
            "candidate_summary": {
                f"block_{index}": {"pairs": index, "note": "x" * 200} for index in range(60)
            },
            "resolution_cycle": {
                "state": "complete",
                "passes": [{"pass_number": index, "auto_merges": index} for index in range(45)],
            },
        },
    )
    tool = _query_tool(session_factory, project, admin_user)

    detail = _run(tool.execute({"action": "get_resolution_run_detail", "run_id": str(run.id)}))

    summary = detail["diagnostics"]["candidate_summary"]
    assert summary["omitted_keys"]
    assert len(summary["omitted_keys"]) + len(summary) - 1 == 60
    cycle = detail["diagnostics"]["resolution_cycle"]
    assert cycle["pass_count"] == 45
    assert len(cycle["passes"]) == 20
    assert cycle["earliest_passes_omitted"] == 25
    # The last passes are the ones that decided the outcome.
    assert cycle["passes"][-1]["pass_number"] == 44
    assert detail["warnings"] == []


def test_get_resolution_run_detail_refuses_another_project_run(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    other_project = Project(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        name="Neighbour",
        owner_id=admin_user.id,
    )
    db_session.add(other_project)
    db_session.commit()
    foreign = _resolution_run(db_session, other_project, counts={}, metadata_json={})
    tool = _query_tool(session_factory, project, admin_user)

    refused = _run(tool.execute({"action": "get_resolution_run_detail", "run_id": str(foreign.id)}))
    assert "not found in this project" in refused["error"]

    missing_id = _run(tool.execute({"action": "get_resolution_run_detail"}))
    assert "run_id must be a UUID string" in missing_id["error"]


def test_resolution_reads_write_nothing(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    _proposed_pair(db_session, project, "Ada Lovelace", "A. Lovelace")
    run = _resolution_run(
        db_session,
        project,
        counts={"activation_gate_blocked": False},
        metadata_json={"candidate_summary": {}},
    )
    tool = _query_tool(session_factory, project, admin_user)

    def _counts() -> tuple[int, ...]:
        return tuple(
            db_session.scalar(select(func.count()).select_from(model)) or 0
            for model in (
                EntityResolutionDecision,
                EntityResolutionCandidate,
                EntityResolutionRun,
            )
        )

    before = _counts()

    _run(tool.execute({"action": "list_resolution_decisions"}))
    _run(tool.execute({"action": "get_resolution_run_detail", "run_id": str(run.id)}))
    _run(tool.execute({"action": "list_resolution_runs"}))

    assert tool.is_read_only() is True
    assert _counts() == before
    decision = db_session.scalars(select(EntityResolutionDecision)).one()
    assert decision.status == "proposed"
    assert decision.decided_at is None


def test_query_schema_declares_the_new_resolution_actions(
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    tool = _query_tool(session_factory, project, admin_user)
    schema = tool.schema()
    actions = schema["parameters"]["properties"]["action"]["enum"]

    assert "list_resolution_decisions" in actions
    assert "get_resolution_run_detail" in actions
    assert "run_id" in schema["parameters"]["properties"]
    assert "entity_type_name" in schema["parameters"]["properties"]


def _review_rows(session_factory, project: Project, user: User) -> list[dict]:
    with principal_scope(AccessPrincipal("user", str(user.id))):
        return _run(
            _query_tool(session_factory, project, user).execute(
                {"action": "list_resolution_decisions"}
            )
        )["rows"]


def test_list_resolution_decisions_shows_restricted_snapshot_values_only_when_cleared(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
) -> None:
    """A snapshot is the entity's whole record, so it obeys property restrictions.

    A property the viewer may not read on the live record must not arrive
    through the frozen snapshot either.
    """

    source = make_entity(db_session, project, "Ada Lovelace", clearance="top secret")
    other = make_entity(db_session, project, "A. Lovelace")
    make_review_candidate(db_session, project, source, other)
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    defined = define_dimension(db_session, project, "hr", ["cleared"])
    requirement = AccessRequirements(
        frozenset({ScopeRequirement(defined.dimension, frozenset({defined.keys["cleared"]}))})
    )
    with owner_role(db_session):
        set_rule_properties(
            db_session,
            project.id,
            AssetKind.ENTITY,
            source.id,
            uuid.uuid4(),
            {"clearance": requirement},
        )
    db_session.commit()

    [viewer_row] = _review_rows(session_factory, project, normal_user)
    assert "clearance" not in viewer_row["source_entity_snapshot"]["properties"]
    assert "top secret" not in str(viewer_row)

    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "cleared")
    [cleared_row] = _review_rows(session_factory, project, normal_user)
    assert cleared_row["source_entity_snapshot"]["properties"]["clearance"] == "top secret"


def test_list_resolution_decisions_hides_a_pair_with_an_unreadable_side(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
) -> None:
    """A record restriction removes the whole pair, exactly like a missing record."""

    source = make_entity(db_session, project, "Ada Lovelace")
    other = make_entity(db_session, project, "A. Lovelace")
    make_review_candidate(db_session, project, source, other)
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    defined = define_dimension(db_session, project, "hr", ["cleared"])
    restrict_entity(db_session, defined, source.id, "cleared")
    db_session.commit()

    assert _review_rows(session_factory, project, normal_user) == []

    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "cleared")
    [row] = _review_rows(session_factory, project, normal_user)
    assert {row["source_entity"]["name"], row["candidate_entity"]["name"]} == {
        "Ada Lovelace",
        "A. Lovelace",
    }
