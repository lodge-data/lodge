"""The automatic product tour is claimed once per account."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.modules.onboarding.tour import claim_auto_tour

pytestmark = pytest.mark.integration


def test_first_claim_starts_the_tour_and_later_claims_do_not(
    user_client: TestClient, normal_user: User, db_session: Session
) -> None:
    first = user_client.post("/api/users/me/tour/claim")
    assert first.status_code == 200, first.text
    assert first.json() == {"claimed": True}

    second = user_client.post("/api/users/me/tour/claim")
    assert second.status_code == 200, second.text
    assert second.json() == {"claimed": False}

    db_session.expire_all()
    stored = db_session.get(User, normal_user.id)
    assert stored is not None and stored.tour_seen_at is not None


def test_claim_is_per_account(db_session: Session, normal_user: User, admin_user: User) -> None:
    assert claim_auto_tour(db_session, user_id=normal_user.id).claimed is True
    assert claim_auto_tour(db_session, user_id=admin_user.id).claimed is True
    assert claim_auto_tour(db_session, user_id=normal_user.id).claimed is False


def test_caller_without_a_user_row_never_claims(db_session: Session) -> None:
    assert claim_auto_tour(db_session, user_id=uuid.uuid4()).claimed is False
