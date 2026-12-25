"""The documented API path finds name-variant duplicates without embeddings.

A coding agent loaded a ``player`` type with planted near-duplicates, started a
run, and got a completed run that considered zero pairs: the implicit contract
was disabled, and enabling probabilistic resolution demanded an embedding lane
the local stack could not provide. This drives the path documented in
``docs/api/coding-agents.md`` end to end through the public routes: the
implicit disabled run is refused with instructions, the minimal contract is
accepted with no embedder, and a run with the default ``apply_auto_merge``
proposes the planted pairs without merging anything.
"""

from __future__ import annotations

import uuid
from itertools import product
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

import backend.modules.ontology.identity_resolution.runs.run_maintenance as run_maintenance
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.models.knowledge.identity_resolution import RESOLUTION_RUN_COMPLETED
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.outcomes import (
    DISTINCT,
    SAME_ENTITY,
    PairResolution,
)
from backend.modules.ontology.identity_resolution.runs.run_dispatch import (
    execute_queued_resolution_run,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

_FIRST = ["Aaron", "Brandon", "Carlos", "Derrick", "Elijah", "Franklin", "Gideon", "Hector"]
_LAST = ["Abernathy", "Okonkwo", "Vasquez", "Lindqvist", "Thibodeaux"]
_TEAMS = ["Bears", "Lions", "Packers", "Vikings"]
_POSITIONS = ["QB", "WR", "RB", "TE", "LB"]
# Typo variants of six roster names, on the same team and position.
_PLANTED = {
    "Aaron Abernathy": "Aaron Abernethy",
    "Brandon Okonkwo": "Brandon Okonkow",
    "Carlos Vasquez": "Carlos Vazquez",
    "Derrick Lindqvist": "Derek Lindqvist",
    "Elijah Thibodeaux": "Elijah Thibodaux",
    "Franklin Abernathy": "Franklyn Abernathy",
}
# The minimal contract from docs/api/coding-agents.md, section 6.
_DOCUMENTED_CONTRACT = {
    "entity_type_name": "player",
    "strategy": "probabilistic_auto",
    "splink_blocking_config": {
        "blocking_rules": ["canonical_name_normalized", "name_trigram"],
    },
    "candidate_storage_policy": {
        "persist_actions": ["review", "auto_merge"],
        "retain_actions": ["review", "auto_merge"],
    },
}


@pytest.fixture(autouse=True)
def _no_embedder_no_broker(monkeypatch: pytest.MonkeyPatch) -> None:
    import backend.api.admin_entity.resolution_runs as run_routes

    for name in ("LODGE_ENTITY_ENCODER_MODEL", "LODGE_ENTITY_ENCODER_MODEL_VERSION"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(run_routes, "enqueue_entity_resolution_run", lambda *, run_id: None)
    monkeypatch.setattr(
        run_maintenance,
        "maintain_committed_identity_resolution_run_tables",
        lambda _session: None,
    )


def _load_roster(client: TestClient, project: Project) -> dict[str, str]:
    created = client.post(
        "/api/admin/entity-types",
        json={
            "project_id": str(project.id),
            "name": "player",
            "display_name": "Player",
            "stratum": "world",
            "properties": [
                {"name": "team", "type": "string", "temporal": False},
                {"name": "position", "type": "string", "temporal": False},
            ],
        },
    )
    assert created.status_code == 201, created.text
    ids: dict[str, str] = {}
    for index, (first, last) in enumerate(product(_FIRST, _LAST)):
        name = f"{first} {last}"
        properties = {
            "team": _TEAMS[index % len(_TEAMS)],
            "position": _POSITIONS[index % len(_POSITIONS)],
        }
        rows = [(name, properties)]
        if name in _PLANTED:
            rows.append((_PLANTED[name], properties))
        for row_name, row_properties in rows:
            response = client.post(
                "/api/ontology/entities",
                json={
                    "project_id": str(project.id),
                    "entity_type": "player",
                    "canonical_name": row_name,
                    "properties": row_properties,
                },
            )
            assert response.status_code == 201, response.text
            ids[row_name] = response.json()["id"]
    return ids


def test_documented_contract_proposes_planted_duplicates_without_merging(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    session_factory,
    install_fake_adjudicator,
) -> None:
    ids = _load_roster(admin_client, project)
    planted_pairs = {frozenset((ids[a], ids[b])) for a, b in _PLANTED.items()}

    def decider(left: Any, right: Any) -> PairResolution:
        if frozenset((str(left.id), str(right.id))) in planted_pairs:
            return PairResolution(SAME_ENTITY, 0.97, "typo variant")
        return PairResolution(DISTINCT, 0.95, "different player")

    install_fake_adjudicator(decider)

    implicit = admin_client.post(
        "/api/admin/entity-resolution-runs",
        json={"project_id": str(project.id), "entity_type_name": "player"},
    )
    assert implicit.status_code == 422, implicit.text
    assert "disabled" in implicit.json()["detail"]
    assert "name_trigram" in implicit.json()["detail"]

    contract = admin_client.post(
        "/api/admin/entity-resolution-contracts",
        json={"project_id": str(project.id), **_DOCUMENTED_CONTRACT},
    )
    assert contract.status_code == 201, contract.text
    assert contract.json()["strategy"] == "probabilistic_auto"
    assert "embedding_ann" not in contract.json()["splink_blocking_config"]["blocking_rules"]

    started = admin_client.post(
        "/api/admin/entity-resolution-runs",
        json={"project_id": str(project.id), "contract_id": contract.json()["id"]},
    )
    assert started.status_code == 201, started.text
    run_id = uuid.UUID(started.json()["id"])
    result = execute_queued_resolution_run(
        db_session, run_id=run_id, progress_session_factory=session_factory
    )
    assert result is not None
    assert result.run.status == RESOLUTION_RUN_COMPLETED

    run = admin_client.get(f"/api/admin/entity-resolution-runs/{run_id}").json()
    assert run["counts"]["candidate_pairs_considered"] >= len(planted_pairs)
    candidates = admin_client.get(f"/api/admin/entity-resolution-runs/{run_id}/candidates")
    assert candidates.status_code == 200, candidates.text
    candidate_pairs = {
        frozenset((row["source_entity_id"], row["candidate_entity_id"]))
        for row in candidates.json()
        if row["action"] == "auto_merge"
    }
    assert candidate_pairs == planted_pairs
    clusters = admin_client.get(f"/api/admin/entity-resolution-runs/{run_id}/clusters")
    assert {frozenset(row["member_entity_ids"]) for row in clusters.json()} == planted_pairs

    proposed = admin_client.get(
        "/api/admin/entity-resolution-decisions",
        params={"project_id": str(project.id), "entity_type": "player", "status": "proposed"},
    )
    assert proposed.status_code == 200, proposed.text
    assert len(proposed.json()) == len(planted_pairs)
    decisions = db_session.exec(
        select(EntityResolutionDecision).where(
            col(EntityResolutionDecision.project_id) == project.id
        )
    ).all()
    assert all(row.status != "accepted" for row in decisions)

    db_session.expire_all()
    archived = db_session.exec(
        select(Entity).where(
            col(Entity.project_id) == project.id,
            col(Entity.archived_at).is_not(None),
        )
    ).all()
    assert archived == []
