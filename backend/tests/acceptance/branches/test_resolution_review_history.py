"""Human identity-resolution review made on a branch is Main's after the merge.

The season branch (``scenario.py``) raises two duplicate proposals and a
reviewer settles both through the review API as "not a match": ``Badgers`` /
``Wolverines`` (two Main teams) and ``John Smith`` / ``J. Smith`` (two players
the branch created). A person's rejection is protected whatever the request
says. After the merge Main must show the decisions and statistics the branch
showed, and Main's next resolution run must treat both pairs as settled: a
rejection left behind would let Main re-propose, and auto-merge, a pair a person
ruled out. Accepted decisions, their
runs, candidates and merge history are covered by a resolution run in
``tests/integration/test_layered_merge_resolution_history.py``: accepting a
decision through the review API on a branch fails today, before any merge.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.modules.ontology.identity_resolution.decisions.terminal_decisions import (
    terminal_decision_pair_keys,
)
from backend.modules.ontology.identity_resolution.types_identifiers import pair_key
from backend.modules.project_branches.main_references import unresolved_main_references
from backend.tests.acceptance.branches import scenario as fixture_scenario
from backend.tests.acceptance.branches.repaired_merge import MERGE_PATHS, merge_via
from backend.tests.acceptance.branches.views import differences, normalized

DECISIONS = "/api/admin/entity-resolution-decisions"


def _propose(
    session: Session, scenario: fixture_scenario.Scenario, entity_type: str, left, right
) -> uuid.UUID:
    decision = EntityResolutionDecision(
        tenant_id=scenario.project.tenant_id,
        project_id=scenario.project.id,
        entity_type_name=entity_type,
        pair_key=pair_key(left, right),
        source_entity_id=left,
        candidate_entity_id=right,
        source_kind="name_similarity",
        evidence_label="name",
        evidence_value="similar names",
    )
    session.add(decision)
    session.flush()
    return decision.id


@pytest.fixture
def reviewed(
    admin_client: TestClient, db_session: Session, branch_built: fixture_scenario.Scenario
) -> dict[str, Any]:
    scenario = branch_built
    with project_branch_scope(scenario.branch.id):
        smith = _propose(
            db_session,
            scenario,
            "player",
            scenario.players["John Smith"],
            scenario.players["J. Smith"],
        )
        rivals = _propose(
            db_session, scenario, "team", scenario.teams["Badgers"], scenario.teams["Wolverines"]
        )
        db_session.commit()
    for decision, protected in ((rivals, True), (smith, False)):
        # A legacy client asking for an unprotected rejection still gets a
        # protected one: the field is no longer part of the API.
        rejected = admin_client.post(
            f"{DECISIONS}/{decision}/reject",
            headers=scenario.headers,
            json={"protected": protected, "note": "not the same"},
        )
        assert rejected.status_code == 200, rejected.text
    db_session.expire_all()
    return {"scenario": scenario, "rivals": rivals, "smith": smith}


def _capture(client: TestClient, reviewed: dict[str, Any], *, branch: bool) -> dict[str, Any]:
    scenario = reviewed["scenario"]
    headers = scenario.headers if branch else {}
    project = str(scenario.project.id)

    def get(path: str, **params: Any) -> Any:
        response = client.get(path, params=params, headers=headers)
        return {"status": response.status_code, "body": response.json()}

    return {
        "decisions": get(DECISIONS, project_id=project, limit=200),
        "rejected": get(DECISIONS, project_id=project, status="rejected"),
        "stats": get(f"{DECISIONS}/stats", project_id=project),
        "john_smith": get(
            f"/api/ontology/entities/{scenario.players['John Smith']}", project_id=project
        ),
    }


@pytest.mark.parametrize("merge_path", MERGE_PATHS)
def test_review_made_on_the_branch_is_mains_after_the_merge(
    admin_client: TestClient,
    db_session: Session,
    reviewed: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    merge_path: str,
    subtests: Any,
) -> None:
    scenario = reviewed["scenario"]
    db_session.expire_all()
    raw_branch = _capture(admin_client, reviewed, branch=True)
    merge_via(merge_path, admin_client, db_session, scenario, monkeypatch)
    raw_main = _capture(admin_client, reviewed, branch=False)
    branch = normalized(raw_branch, scenario, branch=True)
    main = normalized(raw_main, scenario, branch=False)

    with subtests.test(msg="the branch view holds the review"):
        protected = {row["id"]: row["protected"] for row in branch["rejected"]["body"]}
        assert protected == {str(reviewed["rivals"]): True, str(reviewed["smith"]): True}
    with subtests.test(msg="Main reads the review the branch showed"):
        found = differences(branch, main, sorted(branch))
        assert not found, "Main differs from the branch:\n" + "\n".join(found[:40])
    with subtests.test(msg="Main's next resolution run keeps both rejections"):
        for entity_type, (left, right) in (
            ("team", (scenario.teams["Badgers"], scenario.teams["Wolverines"])),
            ("player", (scenario.players["John Smith"], scenario.players["J. Smith"])),
        ):
            settled = pair_key(left, right)
            with project_branch_scope(None):
                terminal = terminal_decision_pair_keys(
                    db_session,
                    tenant_id=scenario.project.tenant_id,
                    project_id=scenario.project.id,
                    entity_type_name=entity_type,
                    contract_id=None,
                    run=None,
                    pair_keys={settled},
                )
            assert terminal == {settled}, entity_type
    with subtests.test(msg="every Main reference resolves on Main"):
        problems = unresolved_main_references(db_session)
        assert not problems, "\n".join(problems)
