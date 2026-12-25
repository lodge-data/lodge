"""OpenMetadataPusher behavior tests."""

from __future__ import annotations

from typing import Any

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.publishing import PublishedDataset
from backend.modules.interop import OpenMetadataPusher
from backend.tests.integration.misc.openmetadata_test_helpers import (
    FakePoster,
    seed_project,
    seed_publication,
    settings,
)

pytestmark = pytest.mark.integration


class TestPusher:
    def _pub(self, db_session: Session, owner: User) -> PublishedDataset:
        return seed_publication(
            db_session,
            owner=owner,
            project=seed_project(db_session, owner),
            citation_metadata={"title": "T", "abstract": "A"},
        )

    def test_disabled_short_circuits(self, db_session: Session, admin_user: User) -> None:
        cfg = settings(enabled=False)
        poster = FakePoster()
        result = OpenMetadataPusher(poster=poster, settings=cfg).push(
            publication=self._pub(db_session, admin_user)
        )
        assert result.success is False
        assert poster.calls == []

    def test_empty_url_does_not_dispatch(self, db_session: Session, admin_user: User) -> None:
        cfg = settings(url="")
        poster = FakePoster()
        result = OpenMetadataPusher(poster=poster, settings=cfg).push(
            publication=self._pub(db_session, admin_user)
        )
        assert result.success is False
        assert poster.calls == []

    def test_success_pushes(self, db_session: Session, admin_user: User) -> None:
        cfg = settings()
        poster = FakePoster(status_code=200)
        result = OpenMetadataPusher(poster=poster, settings=cfg).push(
            publication=self._pub(db_session, admin_user),
            owner_email=admin_user.email,
        )
        assert result.success is True
        assert len(poster.calls) == 1
        call = poster.calls[0]
        assert call["url"] == "https://openmetadata.test/api/v1/containers"
        assert "X-HTTP-Method-Override" not in call["headers"]

    def test_jwt_attached_as_bearer(self, db_session: Session, admin_user: User) -> None:
        cfg = settings(jwt="secret-jwt")
        poster = FakePoster(status_code=200)
        OpenMetadataPusher(poster=poster, settings=cfg).push(
            publication=self._pub(db_session, admin_user)
        )
        assert poster.calls[0]["headers"]["Authorization"] == "Bearer secret-jwt"

    def test_no_jwt_omits_authorization(self, db_session: Session, admin_user: User) -> None:
        cfg = settings(jwt="")
        poster = FakePoster(status_code=200)
        OpenMetadataPusher(poster=poster, settings=cfg).push(
            publication=self._pub(db_session, admin_user)
        )
        assert "Authorization" not in poster.calls[0]["headers"]

    def test_4xx_treated_as_failure(self, db_session: Session, admin_user: User) -> None:
        cfg = settings()
        poster = FakePoster(status_code=400)
        result = OpenMetadataPusher(poster=poster, settings=cfg).push(
            publication=self._pub(db_session, admin_user)
        )
        assert result.success is False

    def test_transport_failure_fails_open(self, db_session: Session, admin_user: User) -> None:
        cfg = settings()
        poster = FakePoster(status_code=None, error="connection refused")
        result = OpenMetadataPusher(poster=poster, settings=cfg).push(
            publication=self._pub(db_session, admin_user)
        )
        assert result.success is False

    def test_buggy_poster_does_not_propagate(self, db_session: Session, admin_user: User) -> None:
        class RaisingPoster:
            def post(self, *args: Any, **kwargs: Any) -> Any:
                raise RuntimeError("buggy poster")

        cfg = settings()
        result = OpenMetadataPusher(poster=RaisingPoster(), settings=cfg).push(
            publication=self._pub(db_session, admin_user)
        )
        assert result.success is False
