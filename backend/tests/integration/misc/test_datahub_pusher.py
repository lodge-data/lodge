"""Integration tests for DataHub push dispatch and settings validation."""

from __future__ import annotations

from typing import Any

import pytest
from sqlmodel import Session

from backend.config import Settings
from backend.models.access.users import User
from backend.models.publishing import PublishedDataset
from backend.modules.interop import ASPECT_DATASET_PROPERTIES, DataHubPusher
from backend.tests.integration.misc.datahub_test_helpers import (
    FakePoster,
    seed_project,
    seed_publication,
    settings,
)

pytestmark = pytest.mark.integration


class TestSettings:
    def test_aws_imds_rejected(self) -> None:
        with pytest.raises(ValueError, match="private/loopback"):
            Settings(datahub_gms_url="http://169.254.169.254")

    def test_loopback_rejected(self) -> None:
        with pytest.raises(ValueError, match="private/loopback"):
            Settings(datahub_gms_url="http://127.0.0.1")

    def test_javascript_url_rejected(self) -> None:
        with pytest.raises(ValueError, match="http"):
            Settings(datahub_gms_url="javascript:alert(1)")

    def test_dns_name_passes(self) -> None:
        cfg = Settings(datahub_gms_url="https://datahub.acme.example.com")
        assert cfg.datahub_gms_url == "https://datahub.acme.example.com"

    def test_trailing_slash_stripped(self) -> None:
        cfg = Settings(datahub_gms_url="https://datahub.acme.example.com/")
        assert cfg.datahub_gms_url == "https://datahub.acme.example.com"

    def test_userinfo_credentials_rejected(self) -> None:
        # /security regression: bearer token must use
        # LODGE_DATAHUB_TOKEN, never URL userinfo. URL
        # credentials would leak via the admin preview
        # response.
        with pytest.raises(ValueError, match="userinfo"):
            Settings(datahub_gms_url="https://user:secret@datahub.example.com")

    def test_query_string_rejected(self) -> None:
        # Same rationale: a token in the query string would
        # leak into preview responses + access logs.
        with pytest.raises(ValueError, match="query string"):
            Settings(datahub_gms_url="https://datahub.example.com?token=secret")


# ---------------------------------------------------------------------------
# DataHubPusher
# ---------------------------------------------------------------------------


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
        result = DataHubPusher(poster=poster, settings=cfg).push(
            publication=self._pub(db_session, admin_user),
            owner_email=admin_user.email,
        )
        assert result.success is False
        assert poster.calls == []

    def test_empty_gms_url_does_not_dispatch(self, db_session: Session, admin_user: User) -> None:
        cfg = settings(gms_url="")
        poster = FakePoster()
        result = DataHubPusher(poster=poster, settings=cfg).push(
            publication=self._pub(db_session, admin_user),
            owner_email=admin_user.email,
        )
        assert result.success is False
        assert poster.calls == []

    def test_success_pushes_two_aspects(self, db_session: Session, admin_user: User) -> None:
        cfg = settings()
        poster = FakePoster(status_code=200)
        result = DataHubPusher(poster=poster, settings=cfg).push(
            publication=self._pub(db_session, admin_user),
            owner_email=admin_user.email,
        )
        # One call per aspect (datasetProperties + ownership).
        assert result.success is True
        assert result.aspects_pushed == 2
        assert len(poster.calls) == 2
        assert poster.calls[0]["url"] == ("https://datahub.test/aspects?action=ingestProposal")

    def test_no_owner_email_skips_ownership_aspect(
        self, db_session: Session, admin_user: User
    ) -> None:
        cfg = settings()
        poster = FakePoster(status_code=200)
        result = DataHubPusher(poster=poster, settings=cfg).push(
            publication=self._pub(db_session, admin_user),
            owner_email=None,
        )
        # Only datasetProperties is pushed.
        assert result.success is True
        assert result.aspects_pushed == 1
        # The single call carries the datasetProperties aspect.
        sent = poster.calls[0]["json_body"]
        assert sent["proposal"]["aspectName"] == ASPECT_DATASET_PROPERTIES

    def test_token_attached_as_bearer(self, db_session: Session, admin_user: User) -> None:
        cfg = settings(token="secret-token")
        poster = FakePoster(status_code=200)
        DataHubPusher(poster=poster, settings=cfg).push(
            publication=self._pub(db_session, admin_user),
            owner_email=admin_user.email,
        )
        assert poster.calls[0]["headers"]["Authorization"] == "Bearer secret-token"

    def test_4xx_treated_as_failure(self, db_session: Session, admin_user: User) -> None:
        cfg = settings()
        poster = FakePoster(status_code=400)
        result = DataHubPusher(poster=poster, settings=cfg).push(
            publication=self._pub(db_session, admin_user),
            owner_email=admin_user.email,
        )
        assert result.success is False

    def test_transport_failure_fails_open(self, db_session: Session, admin_user: User) -> None:
        cfg = settings()
        poster = FakePoster(status_code=None, error="connection refused")
        result = DataHubPusher(poster=poster, settings=cfg).push(
            publication=self._pub(db_session, admin_user),
            owner_email=admin_user.email,
        )
        # Must NOT raise.
        assert result.success is False

    def test_partial_push_reports_failure(self, db_session: Session, admin_user: User) -> None:
        # /simplify regression: when the second aspect fails
        # mid-loop, success MUST be False even though one
        # aspect did push. The aspects_pushed counter stays
        # for diagnostics.
        cfg = settings()

        class TwoAspectFlipPoster:
            """Returns 200 on call 1, 500 on call 2."""

            def __init__(self) -> None:
                self.calls = 0

            def post(self, *args: Any, **kwargs: Any) -> tuple[Any, Any]:
                self.calls += 1
                if self.calls == 1:
                    return (200, None)
                return (500, None)

        poster = TwoAspectFlipPoster()
        result = DataHubPusher(poster=poster, settings=cfg).push(
            publication=self._pub(db_session, admin_user),
            owner_email=admin_user.email,
        )
        assert result.success is False
        assert result.aspects_pushed == 1

    def test_buggy_poster_does_not_propagate(self, db_session: Session, admin_user: User) -> None:
        class RaisingPoster:
            def post(self, *args: Any, **kwargs: Any) -> Any:
                raise RuntimeError("buggy poster")

        cfg = settings()
        result = DataHubPusher(poster=RaisingPoster(), settings=cfg).push(
            publication=self._pub(db_session, admin_user),
            owner_email=admin_user.email,
        )
        assert result.success is False
