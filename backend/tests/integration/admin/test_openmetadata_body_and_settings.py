"""FQN, payload, and settings validation tests for OpenMetadata push."""

from __future__ import annotations

from typing import Any

import pytest
from sqlmodel import Session

from backend.config import Settings
from backend.models.access.users import User
from backend.models.publishing import PublishedDataset
from backend.modules.interop import (
    OpenMetadataInvalidServiceNameError,
    build_container_body,
    container_fqn,
)
from backend.tests.integration.misc.openmetadata_test_helpers import seed_project, seed_publication

pytestmark = pytest.mark.integration


class TestFqn:
    def test_canonical_shape(self) -> None:
        fqn = container_fqn(
            service_name="lodge",
            publication_id="11111111-1111-1111-1111-111111111111",
        )
        assert fqn == "lodge.publication-11111111-1111-1111-1111-111111111111"

    def test_invalid_service_name_rejected(self) -> None:
        for bad in ("with space", "with.dot", "1starts-digit", "", "x" * 100):
            with pytest.raises(OpenMetadataInvalidServiceNameError):
                container_fqn(service_name=bad, publication_id="x")


class TestContainerBody:
    def _pub(self, db_session: Session, owner: User, **kwargs: Any) -> PublishedDataset:
        return seed_publication(
            db_session,
            owner=owner,
            project=seed_project(db_session, owner),
            **kwargs,
        )

    def test_full_citation(self, db_session: Session, admin_user: User) -> None:
        pub = self._pub(
            db_session,
            admin_user,
            label="Internal Label",
            citation_metadata={
                "title": "Cited Title",
                "abstract": "An abstract.",
                "publisher": "Acme Lab",
                "license": "CC-BY-4.0",
                "doi": "10.5072/test",
                "publication_year": 2025,
            },
        )
        body = build_container_body(
            publication=pub,
            citation_metadata=pub.citation_metadata,
            service_name="lodge",
        )
        assert body["name"] == f"publication-{pub.id}"
        assert body["displayName"] == "Cited Title"
        assert body["description"] == "An abstract."
        assert body["service"] == "lodge"
        ext = body["extension"]
        assert ext["sourceType"] == "document_workspace"
        assert ext["visibility"] == "org"
        assert ext["publisher"] == "Acme Lab"
        assert ext["license"] == "CC-BY-4.0"
        assert ext["doi"] == "10.5072/test"
        assert ext["publicationYear"] == "2025"

    def test_falls_back_when_no_citation(self, db_session: Session, admin_user: User) -> None:
        pub = self._pub(db_session, admin_user, label="Bare", citation_metadata=None)
        body = build_container_body(
            publication=pub,
            citation_metadata=None,
            service_name="lodge",
        )
        assert body["displayName"] == "Bare"
        assert body["description"] == "Some description"
        assert body.get("extension") in (None, {}) or "publisher" not in body.get("extension", {})

    def test_owner_email_landed(self, db_session: Session, admin_user: User) -> None:
        pub = self._pub(db_session, admin_user)
        body = build_container_body(
            publication=pub,
            citation_metadata=pub.citation_metadata,
            service_name="lodge",
            owner_email="alice@example.com",
        )
        assert body["owners"] == [{"type": "user", "name": "alice@example.com"}]

    def test_owner_email_strips_all_control_chars(
        self, db_session: Session, admin_user: User
    ) -> None:
        pub = self._pub(db_session, admin_user)
        for bad_char in ("\n", "\r", "\x00", "\t", "\x01", "\x7f"):
            body = build_container_body(
                publication=pub,
                citation_metadata=pub.citation_metadata,
                service_name="lodge",
                owner_email=f"evil{bad_char}attacker@example.com",
            )
            assert body["owners"] == [{"type": "user", "name": "evilattacker@example.com"}]

    def test_source_url_when_frontend_url_set(self, db_session: Session, admin_user: User) -> None:
        pub = self._pub(db_session, admin_user)
        body = build_container_body(
            publication=pub,
            citation_metadata=pub.citation_metadata,
            service_name="lodge",
            frontend_url="https://lodge.example.org/",
        )
        assert body["sourceUrl"] == (f"https://lodge.example.org/publications/{pub.id}")

    def test_no_source_url_when_frontend_url_empty(
        self, db_session: Session, admin_user: User
    ) -> None:
        pub = self._pub(db_session, admin_user)
        body = build_container_body(
            publication=pub,
            citation_metadata=pub.citation_metadata,
            service_name="lodge",
            frontend_url="",
        )
        assert "sourceUrl" not in body


class TestSettings:
    def test_aws_imds_rejected(self) -> None:
        with pytest.raises(ValueError, match="private/loopback"):
            Settings(openmetadata_url="http://169.254.169.254")

    def test_loopback_rejected(self) -> None:
        with pytest.raises(ValueError, match="private/loopback"):
            Settings(openmetadata_url="http://127.0.0.1")

    def test_javascript_url_rejected(self) -> None:
        with pytest.raises(ValueError, match="http"):
            Settings(openmetadata_url="javascript:alert(1)")

    def test_userinfo_credentials_rejected(self) -> None:
        with pytest.raises(ValueError, match="userinfo"):
            Settings(openmetadata_url="https://user:secret@openmetadata.example.com")

    def test_query_string_rejected(self) -> None:
        with pytest.raises(ValueError, match="query string"):
            Settings(openmetadata_url="https://openmetadata.example.com?token=secret")

    def test_dns_name_passes(self) -> None:
        cfg = Settings(openmetadata_url="https://openmetadata.acme.example.com")
        assert cfg.openmetadata_url == "https://openmetadata.acme.example.com"

    def test_trailing_slash_stripped(self) -> None:
        cfg = Settings(openmetadata_url="https://openmetadata.acme.example.com/")
        assert cfg.openmetadata_url == "https://openmetadata.acme.example.com"
