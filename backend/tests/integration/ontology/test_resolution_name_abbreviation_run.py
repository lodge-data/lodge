"""A roster label like "LM" reaches review as a candidate for Lena Morrow.

A roster may name managers by initials and first names. The fuzzy lanes
never paired "LM" with "Lena Morrow", so nobody was asked, and a transform
matched labels in SQL instead. With ``name_abbreviation`` on the contract a
normal run proposes those pairs, and nothing merges until a person accepts.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

import backend.modules.ontology.identity_resolution.runs.run_maintenance as run_maintenance
from backend.models.knowledge.entities import Entity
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

_STAFF = ["Lena Morrow", "Adrian Holloway", "Theo Harlan", "William Abbott", "LM", "Adrian", "Will"]
_SAME = {("LM", "Lena Morrow"), ("Adrian", "Adrian Holloway"), ("Will", "William Abbott")}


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


def _load_staff(client: TestClient, project: Project) -> dict[str, str]:
    created = client.post(
        "/api/admin/entity-types",
        json={
            "project_id": str(project.id),
            "name": "staff_member",
            "display_name": "Staff member",
            "stratum": "world",
            "properties": [],
        },
    )
    assert created.status_code == 201, created.text
    ids: dict[str, str] = {}
    for name in _STAFF:
        response = client.post(
            "/api/ontology/entities",
            json={
                "project_id": str(project.id),
                "entity_type": "staff_member",
                "canonical_name": name,
                "properties": {},
            },
        )
        assert response.status_code == 201, response.text
        ids[name] = response.json()["id"]
    return ids


def _run_candidates(
    client: TestClient, db_session: Session, project: Project, session_factory, rules: list[str]
) -> set[frozenset[str]]:
    contract = client.post(
        "/api/admin/entity-resolution-contracts",
        json={
            "project_id": str(project.id),
            "entity_type_name": "staff_member",
            "strategy": "probabilistic_auto",
            "splink_blocking_config": {"blocking_rules": rules},
            "candidate_storage_policy": {
                "persist_actions": ["review", "auto_merge"],
                "retain_actions": ["review", "auto_merge"],
            },
        },
    )
    assert contract.status_code == 201, contract.text
    started = client.post(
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
    candidates = client.get(f"/api/admin/entity-resolution-runs/{run_id}/candidates")
    assert candidates.status_code == 200, candidates.text
    return {
        frozenset((row["source_entity_id"], row["candidate_entity_id"]))
        for row in candidates.json()
        if row["action"] == "auto_merge"
    }


def test_roster_labels_are_proposed_for_review_and_nothing_merges(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    session_factory,
    install_fake_adjudicator,
) -> None:
    ids = _load_staff(admin_client, project)
    same = {frozenset((ids[label], ids[name])) for label, name in _SAME}

    def decider(left: Any, right: Any) -> PairResolution:
        if frozenset((str(left.id), str(right.id))) in same:
            return PairResolution(SAME_ENTITY, 0.97, "the roster's label for this person")
        return PairResolution(DISTINCT, 0.95, "different person")

    install_fake_adjudicator(decider)

    proposed = _run_candidates(
        admin_client,
        db_session,
        project,
        session_factory,
        ["canonical_name_normalized", "name_trigram", "name_abbreviation"],
    )

    assert proposed == same
    archived = db_session.exec(
        select(Entity).where(
            col(Entity.project_id) == project.id,
            col(Entity.archived_at).is_not(None),
        )
    ).all()
    assert archived == []


def test_without_the_rule_the_fuzzy_lanes_never_ask_about_kt(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    session_factory,
    install_fake_adjudicator,
) -> None:
    ids = _load_staff(admin_client, project)
    same = {frozenset((ids[label], ids[name])) for label, name in _SAME}

    def decider(left: Any, right: Any) -> PairResolution:
        if frozenset((str(left.id), str(right.id))) in same:
            return PairResolution(SAME_ENTITY, 0.97, "the roster's label for this person")
        return PairResolution(DISTINCT, 0.95, "different person")

    install_fake_adjudicator(decider)

    proposed = _run_candidates(
        admin_client,
        db_session,
        project,
        session_factory,
        ["canonical_name_normalized", "name_trigram"],
    )

    assert frozenset((ids["LM"], ids["Lena Morrow"])) not in proposed
