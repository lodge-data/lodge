"""Integration tests for the DataCite DOI mint endpoint.

Uses FastAPI's dependency_overrides to inject a fake DataCite
client, so these tests run against the real DB + auth stack but
never hit the DataCite network. A real-credentials end-to-end
test lives under a marker that CI skips.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import pytest
from fastapi import HTTPException, status
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.api.integrations.datacite import get_datacite_client
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.models.publishing import (
    CitationCreator,
    CitationMetadata,
    PublishedDataset,
)
from backend.modules.publishing.datacite import (
    DataCiteNetworkError,
    DataCiteResponseError,
    DataCiteResult,
)

pytestmark = pytest.mark.integration


def _seed_publication(
    db_session: Session,
    project: Project,
    user_id: uuid.UUID,
    *,
    citation: CitationMetadata | None = None,
) -> PublishedDataset:
    pub = PublishedDataset(
        id=uuid.uuid4(),
        project_id=project.id,
        source_type="document_workspace",
        source_id=uuid.uuid4(),
        source_name_at_publish="Test Workspace",
        published_by=user_id,
        visibility="org",
        label="Test Publication",
        description="A test publication.",
        schema_version=1,
        payload={},
        citation_metadata=(citation or _valid_citation()).model_dump(mode="json"),
    )
    db_session.add(pub)
    db_session.commit()
    db_session.refresh(pub)
    return pub


def _valid_citation() -> CitationMetadata:
    return CitationMetadata(
        creators=[CitationCreator(name="Jane Doe")],
        title="Sample Dataset",
        publisher="Lodge",
        publication_year=2026,
    )


@dataclass
class _FakeClient:
    """Test double for :class:`DataCiteClient` — lets us assert on
    the exact payload that would have been sent to DataCite."""

    doi_to_return: str = "10.5072/fake-abc"
    calls: list[dict[str, Any]] = None
    exception_to_raise: Exception | None = None

    def __post_init__(self) -> None:
        if self.calls is None:
            self.calls = []

    def register_doi(self, payload: dict[str, Any]) -> DataCiteResult:
        self.calls.append(payload)
        if self.exception_to_raise is not None:
            raise self.exception_to_raise
        return DataCiteResult(
            doi=self.doi_to_return,
            raw={"data": {"attributes": {"doi": self.doi_to_return}}},
        )


@pytest.fixture
def fake_client(app):
    """Install a fake DataCite client + tear down on exit. Attaches
    the override to the per-test ``app`` fixture (from conftest) so
    the TestClient rebuild sees it."""
    client = _FakeClient()

    def _override():
        return client

    app.dependency_overrides[get_datacite_client] = _override
    yield client
    app.dependency_overrides.pop(get_datacite_client, None)


class TestMintEndpoint:
    def test_happy_path(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
        admin_user,
        fake_client,
    ) -> None:
        pub = _seed_publication(db_session, project, admin_user.id)
        res = admin_client.post(f"/api/publications/{pub.id}/doi")
        assert res.status_code == 200, res.text
        assert res.json() == {"doi": "10.5072/fake-abc"}

        # Client was called with a properly-shaped payload.
        assert len(fake_client.calls) == 1
        body = fake_client.calls[0]
        assert body["data"]["type"] == "dois"
        assert body["data"]["attributes"]["titles"] == [{"title": "Sample Dataset"}]

        # DOI persisted on citation_metadata.
        db_session.expire_all()
        reloaded = db_session.get(PublishedDataset, pub.id)
        assert reloaded.citation_metadata["doi"] == "10.5072/fake-abc"

    def test_emits_domain_event(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
        admin_user,
        fake_client,
    ) -> None:
        pub = _seed_publication(db_session, project, admin_user.id)
        admin_client.post(f"/api/publications/{pub.id}/doi")
        events = db_session.scalars(
            select(DomainEvent)
            .where(col(DomainEvent.verb) == "publication.doi.minted")
            .where(col(DomainEvent.project_id) == project.id)
        ).all()
        assert len(events) == 1
        assert events[0].payload["doi"] == "10.5072/fake-abc"


class TestErrorPaths:
    def test_missing_publication_returns_404(
        self,
        admin_client: TestClient,
        fake_client,
    ) -> None:
        res = admin_client.post(f"/api/publications/{uuid.uuid4()}/doi")
        assert res.status_code == 404

    def test_publication_without_citation_returns_400(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
        admin_user,
        fake_client,
    ) -> None:
        pub = PublishedDataset(
            id=uuid.uuid4(),
            project_id=project.id,
            source_type="document_workspace",
            source_id=uuid.uuid4(),
            source_name_at_publish="W",
            published_by=admin_user.id,
            visibility="org",
            label="No citation",
            schema_version=1,
            payload={},
            citation_metadata=None,
        )
        db_session.add(pub)
        db_session.commit()
        res = admin_client.post(f"/api/publications/{pub.id}/doi")
        assert res.status_code == 400
        assert "citation" in res.json()["detail"].lower()

    def test_already_minted_returns_409(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
        admin_user,
        fake_client,
    ) -> None:
        pub = _seed_publication(
            db_session,
            project,
            admin_user.id,
            citation=CitationMetadata(
                creators=[CitationCreator(name="Jane")],
                title="Already Done",
                publisher="Lodge",
                publication_year=2026,
                doi="10.1234/already",
            ),
        )
        res = admin_client.post(f"/api/publications/{pub.id}/doi")
        assert res.status_code == 409
        assert "already has a DOI" in res.json()["detail"]
        # Fake client should NEVER have been called — the pre-check
        # catches it locally.
        assert fake_client.calls == []

    def test_datacite_not_configured_returns_503(
        self,
        app,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
        admin_user,
    ) -> None:
        # Override with a factory that raises the HTTPException
        # the real dependency produces when creds are missing.
        # We don't rely on the real build_client_from_settings
        # here because the test settings have datacite disabled
        # regardless — replicating the dep's behavior keeps the
        # test focused on endpoint error mapping.
        def _override():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="DataCite integration is not available",
            )

        app.dependency_overrides[get_datacite_client] = _override
        try:
            pub = _seed_publication(db_session, project, admin_user.id)
            res = admin_client.post(f"/api/publications/{pub.id}/doi")
            assert res.status_code == 503
            # Generic message — doesn't leak which env var is blank.
            assert "password" not in res.json()["detail"].lower()
            assert "repository_id" not in res.json()["detail"].lower()
        finally:
            app.dependency_overrides.pop(get_datacite_client, None)

    def test_datacite_4xx_returns_400_with_sanitized_detail(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
        admin_user,
        fake_client,
    ) -> None:
        # DataCite's raw error text is intentionally NOT forwarded
        # to the caller — in a shared-repository model one
        # project's error could leak diagnostic info about another
        # project's DOI state. Operators get the full detail via
        # the server log instead.
        fake_client.exception_to_raise = DataCiteResponseError(
            status_code=422,
            errors=[{"title": "url is invalid", "source": "other-tenant-x"}],
        )
        pub = _seed_publication(db_session, project, admin_user.id)
        res = admin_client.post(f"/api/publications/{pub.id}/doi")
        assert res.status_code == 400
        body = res.json()["detail"]
        # Generic guidance; no raw DataCite payload or foreign ids.
        assert "DataCite rejected the citation metadata" in body
        assert "url is invalid" not in body
        assert "other-tenant-x" not in body

    def test_datacite_5xx_returns_502(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
        admin_user,
        fake_client,
    ) -> None:
        fake_client.exception_to_raise = DataCiteResponseError(
            status_code=503,
            errors=[{"title": "upstream down"}],
        )
        pub = _seed_publication(db_session, project, admin_user.id)
        res = admin_client.post(f"/api/publications/{pub.id}/doi")
        assert res.status_code == 502

    def test_network_failure_returns_502(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
        admin_user,
        fake_client,
    ) -> None:
        # DataCiteNetworkError → 502. A DNS / TLS / timeout /
        # connection-refused failure is a transient upstream
        # problem; automated retriers should retry (5xx) rather
        # than give up (4xx).
        fake_client.exception_to_raise = DataCiteNetworkError("DataCite request failed: timeout")
        pub = _seed_publication(db_session, project, admin_user.id)
        res = admin_client.post(f"/api/publications/{pub.id}/doi")
        assert res.status_code == 502
        assert "unreachable" in res.json()["detail"].lower()
