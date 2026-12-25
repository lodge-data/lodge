"""Source identifiers resolve to the live entity, following identity-resolution merges."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.ontology.identifier_claims.resolution import MAX_CLAIM_ROWS
from backend.tests.api.misc.identifier_resolve_helpers import (
    NAMESPACE,
    _bob_jones,
    _claim,
    _items,
    _merge,
    _resolve,
    _team,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_merged_member_identifier_resolves_to_the_survivor(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    survivor, first, second = _bob_jones(db_session, project)

    items = _items(_resolve(admin_client, project, ["103361", "103360"]))

    orphan = items["103361"]
    assert orphan["status"] == "resolved"
    assert orphan["reason"] is None
    assert [match["entity_id"] for match in orphan["matches"]] == [str(survivor.id)]
    match = orphan["matches"][0]
    assert match["matched_via"] == "merged_member"
    assert match["canonical_name"] == "Bob Jones University men basketball"
    assert match["entity_type"] == "team"
    assert sorted(match["merged_member_ids"]) == sorted([str(first.id), str(second.id)])

    direct = items["103360"]
    assert direct["status"] == "resolved"
    assert direct["matches"][0]["entity_id"] == str(survivor.id)
    assert direct["matches"][0]["matched_via"] == "direct"
    assert direct["matches"][0]["merged_member_ids"] == []


def test_survivor_that_is_its_own_member_resolves_directly(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    standing = _team(db_session, project, "Standing alone")
    merged_away = _team(db_session, project, "Merged away")
    keeper = _team(db_session, project, "Keeper")
    _claim(db_session, project, standing, "5")
    _claim(db_session, project, merged_away, "6")
    _merge(db_session, project, [(keeper, merged_away), (standing, standing)])

    items = _items(_resolve(admin_client, project, ["5", "6"]))

    assert items["5"]["matches"][0]["entity_id"] == str(standing.id)
    assert items["5"]["matches"][0]["matched_via"] == "direct"
    assert items["6"]["matches"][0]["entity_id"] == str(keeper.id)
    assert items["6"]["matches"][0]["matched_via"] == "merged_member"


def test_direct_claim_wins_but_still_lists_merged_members_with_the_same_value(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    survivor = _team(db_session, project, "Survivor")
    member = _team(db_session, project, "Member")
    _claim(db_session, project, survivor, "77")
    _claim(db_session, project, member, "77")
    _merge(db_session, project, [(survivor, member)])

    item = _items(_resolve(admin_client, project, ["77"]))["77"]

    assert item["status"] == "resolved"
    assert item["matches"][0]["matched_via"] == "direct"
    assert item["matches"][0]["merged_member_ids"] == [str(member.id)]


def test_chained_merges_resolve_to_the_final_survivor(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    first = _team(db_session, project, "First")
    second = _team(db_session, project, "Second")
    third = _team(db_session, project, "Third")
    _claim(db_session, project, first, "1")
    _merge(db_session, project, [(second, first)])
    _merge(db_session, project, [(third, second)])

    item = _items(_resolve(admin_client, project, ["1"]))["1"]

    assert [match["entity_id"] for match in item["matches"]] == [str(third.id)]
    assert item["matches"][0]["merged_member_ids"] == [str(first.id)]


def test_revoked_claims_are_ignored(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    entity = _team(db_session, project, "Revoked")
    _claim(db_session, project, entity, "9", revoked=True)
    db_session.commit()

    item = _items(_resolve(admin_client, project, ["9"]))["9"]

    assert item["status"] == "unresolved"
    assert item["reason"] == "no_live_match"
    assert item["matches"] == []


def test_a_value_naming_two_live_entities_is_ambiguous_and_reports_both(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    one = _team(db_session, project, "One")
    two = _team(db_session, project, "Two")
    _claim(db_session, project, one, "42")
    _claim(db_session, project, two, "42")
    db_session.commit()

    item = _items(_resolve(admin_client, project, ["42"]))["42"]

    assert item["status"] == "ambiguous"
    assert {match["entity_id"] for match in item["matches"]} == {str(one.id), str(two.id)}


def test_every_value_is_returned_in_request_order(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    entity = _team(db_session, project, "Known")
    _claim(db_session, project, entity, "103360")
    db_session.commit()

    # JSON numbers are accepted, a duplicate keeps its own slot, and an
    # identifier nobody claimed is reported rather than dropped.
    response = _resolve(admin_client, project, [103360, "nobody", " 103360 ", "103360"])

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["namespace"] == NAMESPACE
    assert [item["value"] for item in body["items"]] == ["103360", "nobody", " 103360 ", "103360"]
    assert [item["status"] for item in body["items"]] == [
        "resolved",
        "unresolved",
        "resolved",
        "resolved",
    ]
    assert body["items"][1]["normalized_value"] == "nobody"


def test_a_value_the_namespace_rejects_is_unresolved_as_invalid(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    response = _resolve(admin_client, project, ["not-an-orcid"], namespace="orcid")

    item = _items(response)["not-an-orcid"]
    assert item["status"] == "unresolved"
    assert item["reason"] == "invalid_value"
    assert item["normalized_value"] is None


def test_entity_type_filters_the_answer(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    team = _team(db_session, project, "Team", entity_type="team")
    player = _team(db_session, project, "Player", entity_type="player")
    _claim(db_session, project, team, "12")
    _claim(db_session, project, player, "12")
    db_session.commit()

    typed = _items(_resolve(admin_client, project, ["12"], entity_type="player"))["12"]
    untyped = _items(_resolve(admin_client, project, ["12"]))["12"]

    assert [match["entity_id"] for match in typed["matches"]] == [str(player.id)]
    assert untyped["status"] == "ambiguous"


def test_values_are_capped_and_validated(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    assert _resolve(admin_client, project, [str(n) for n in range(1000)]).status_code == 200
    assert _resolve(admin_client, project, [str(n) for n in range(1001)]).status_code == 422
    assert _resolve(admin_client, project, []).status_code == 422
    assert _resolve(admin_client, project, [""]).status_code == 422
    assert _resolve(admin_client, project, ["x" * 513]).status_code == 422
    assert _resolve(admin_client, project, ["1"], namespace="!!!").status_code == 422


def test_matching_more_claims_than_a_request_may_read_is_refused(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.modules.ontology.identifier_claims import resolution

    for index in range(3):
        _claim(db_session, project, _team(db_session, project, f"T{index}"), "same")
    db_session.commit()
    monkeypatch.setattr(resolution, "MAX_CLAIM_ROWS", 2)

    response = _resolve(admin_client, project, ["same"])

    assert response.status_code == 422
    assert "identifier claims" in response.json()["detail"]
    assert MAX_CLAIM_ROWS > 2


def test_claims_in_another_project_never_answer(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    other = Project(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        name="Other",
        description="",
        owner_id=admin_user.id,
    )
    db_session.add(other)
    db_session.flush()
    foreign = _team(db_session, other, "Foreign")
    _claim(db_session, other, foreign, "103361")
    db_session.commit()

    item = _items(_resolve(admin_client, project, ["103361"]))["103361"]

    assert item["status"] == "unresolved"


def test_a_caller_without_access_to_the_project_is_refused(
    user_client: TestClient, db_session: Session, project: Project
) -> None:
    _claim(db_session, project, _team(db_session, project, "Secret"), "1")
    db_session.commit()

    response = _resolve(user_client, project, ["1"])

    assert response.status_code in {403, 404}
    assert "Secret" not in response.text
