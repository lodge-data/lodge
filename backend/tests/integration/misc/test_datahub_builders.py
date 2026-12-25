"""Integration tests for DataHub URNs, aspects, and MCP envelopes."""

from __future__ import annotations

import json
from typing import Any

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.publishing import PublishedDataset
from backend.modules.interop import (
    ASPECT_DATASET_PROPERTIES,
    DataHubInvalidEnvError,
    DataHubInvalidPlatformError,
    build_dataset_properties_aspect,
    build_mcp,
    build_ownership_aspect,
    dataset_urn,
)
from backend.tests.integration.misc.datahub_test_helpers import seed_project, seed_publication

pytestmark = pytest.mark.integration


class TestDatasetUrn:
    def test_canonical_shape(self) -> None:
        urn = dataset_urn(
            platform_name="lodge",
            env="PROD",
            publication_id="11111111-1111-1111-1111-111111111111",
        )
        assert urn == (
            "urn:li:dataset:(urn:li:dataPlatform:lodge,11111111-1111-1111-1111-111111111111,PROD)"
        )

    def test_invalid_platform_rejected(self) -> None:
        for bad in ("Spaces here", "UPPER", "with/slash", "", "x" * 100):
            with pytest.raises(DataHubInvalidPlatformError):
                dataset_urn(platform_name=bad, env="PROD", publication_id="x")

    def test_invalid_env_rejected(self) -> None:
        for bad in ("prod", "Prod", "1PROD", "", "x" * 40):
            with pytest.raises(DataHubInvalidEnvError):
                dataset_urn(
                    platform_name="lodge",
                    env=bad,
                    publication_id="x",
                )

    def test_dev_env_accepted(self) -> None:
        urn = dataset_urn(
            platform_name="lodge",
            env="DEV",
            publication_id="abc",
        )
        assert urn.endswith(",DEV)")


# ---------------------------------------------------------------------------
# Aspects
# ---------------------------------------------------------------------------


class TestAspectBuilders:
    def _pub(self, db_session: Session, owner: User, **kwargs: Any) -> PublishedDataset:
        return seed_publication(
            db_session,
            owner=owner,
            project=seed_project(db_session, owner),
            **kwargs,
        )

    def test_dataset_properties_with_full_citation(
        self, db_session: Session, admin_user: User
    ) -> None:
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
        aspect = build_dataset_properties_aspect(
            publication=pub, citation_metadata=pub.citation_metadata
        )
        # Title prefers citation; description from abstract.
        assert aspect["name"] == "Cited Title"
        assert aspect["description"] == "An abstract."
        # Custom properties carry the rich set.
        cps = aspect["customProperties"]
        assert cps["sourceType"] == "document_workspace"
        assert cps["visibility"] == "org"
        assert cps["publisher"] == "Acme Lab"
        assert cps["license"] == "CC-BY-4.0"
        assert cps["doi"] == "10.5072/test"
        assert cps["publicationYear"] == "2025"

    def test_dataset_properties_without_citation_falls_back(
        self, db_session: Session, admin_user: User
    ) -> None:
        pub = self._pub(
            db_session,
            admin_user,
            label="Bare Pub",
            citation_metadata=None,
        )
        aspect = build_dataset_properties_aspect(publication=pub, citation_metadata=None)
        # Falls back to publication-level fields.
        assert aspect["name"] == "Bare Pub"
        assert aspect["description"] == "Some description"

    def test_ownership_with_email(self, db_session: Session, admin_user: User) -> None:
        pub = self._pub(db_session, admin_user)
        aspect = build_ownership_aspect(publication=pub, owner_email="alice@example.com")
        assert aspect is not None
        assert aspect["owners"][0]["owner"] == "urn:li:corpuser:alice@example.com"
        assert aspect["owners"][0]["type"] == "DATAOWNER"

    def test_ownership_returns_none_without_email(
        self, db_session: Session, admin_user: User
    ) -> None:
        pub = self._pub(db_session, admin_user)
        assert build_ownership_aspect(publication=pub, owner_email=None) is None
        assert build_ownership_aspect(publication=pub, owner_email="") is None

    def test_ownership_strips_all_control_chars(
        self, db_session: Session, admin_user: User
    ) -> None:
        # /security regression: ALL ASCII control characters
        # (\\x00..\\x1f, \\x7f) must be stripped from the email
        # before it lands in the URN. A null byte or DEL would
        # produce malformed URN input on DataHub's side.
        pub = self._pub(db_session, admin_user)
        for bad_char in ("\n", "\r", "\x00", "\t", "\x01", "\x7f"):
            aspect = build_ownership_aspect(
                publication=pub,
                owner_email=f"evil{bad_char}attacker@example.com",
            )
            assert aspect is not None
            urn_value = aspect["owners"][0]["owner"]
            assert bad_char not in urn_value, f"control char {bad_char!r} not stripped from URN"
            # The cleaned email is still recognizable.
            assert "attacker@example.com" in urn_value


# ---------------------------------------------------------------------------
# MCP envelope
# ---------------------------------------------------------------------------


class TestMcp:
    def test_envelope_shape(self) -> None:
        mcp = build_mcp(
            urn="urn:li:dataset:(urn:li:dataPlatform:p,n,PROD)",
            aspect_name=ASPECT_DATASET_PROPERTIES,
            aspect_value={"name": "X"},
        )
        proposal = mcp["proposal"]
        assert proposal["entityType"] == "dataset"
        assert proposal["aspectName"] == ASPECT_DATASET_PROPERTIES
        assert proposal["changeType"] == "UPSERT"
        # Aspect value is a JSON-encoded STRING per DataHub spec.
        assert proposal["aspect"]["contentType"] == "application/json"
        assert json.loads(proposal["aspect"]["value"]) == {"name": "X"}
