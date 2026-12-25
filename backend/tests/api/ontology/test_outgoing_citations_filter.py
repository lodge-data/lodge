"""Tests for the query filters on the citations endpoint.

The endpoint's ``direction`` param follows Lodge's data-flow
convention (upstream→downstream): a citation edge points from the
cited asset (source / upstream) to the citing asset (target /
downstream). So when a user authors "asset X cites asset Y", the
edge is ``upstream=Y, downstream=X``, and querying X's citations
sees this row as ``direction="incoming"`` (Y flows into X).

The cite-button panel uses ``?direction=incoming&emitter_kind=user_direct``
to fetch only the citations the user has authored *from* the asset
they're viewing. These tests pin that contract — the direction
filter respects the data-flow semantics, the emitter_kind filter
scopes to user-authored rows, both filters compose, and the default
(no filters) returns every citation in either direction.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.assets.edges import EMITTER_KIND_USER_DIRECT, EmitterEnvelope
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.lineage.service import (
    CitationSource,
    record_citations,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _seed_document(session: Session, project: Project, title: str) -> Document:
    doc = Document(
        project_id=project.id,
        title=title,
        source_path=f"/seed/{title}",
        chunk_count=0,
    )
    session.add(doc)
    session.commit()
    session.refresh(doc)
    return doc


def _record_citation(
    session: Session,
    *,
    citing: Document,
    cited: Document,
    edge_type: str,
    emitter_kind: str,
    user_id: uuid.UUID | None = None,
) -> None:
    record_citations(
        session,
        target_kind=AssetKind.DOCUMENT,
        target_id=citing.id,
        sources=[
            CitationSource(
                kind=AssetKind.DOCUMENT,
                id=cited.id,
                edge_type=edge_type,
            )
        ],
        emitter=EmitterEnvelope(emitter_kind=emitter_kind, user_id=user_id),
        expected_project_id=citing.project_id,
    )
    session.commit()


class TestOutgoingCitationsFilter:
    def test_user_authored_filter_excludes_other_kinds(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
        admin_user: User,
    ) -> None:
        """Filter for "the user's citations made FROM this asset":
        ``direction=incoming`` + ``emitter_kind=user_direct``. The
        edge cited→citer is incoming-to-citer in the data-flow model."""
        citer = _seed_document(db_session, project, "citer.txt")
        cited_a = _seed_document(db_session, project, "cited-a.txt")
        cited_b = _seed_document(db_session, project, "cited-b.txt")
        downstream_citer = _seed_document(db_session, project, "downstream.txt")

        # User-authored citation from citer → cited_a. In edge terms
        # this writes cited_a→citer, so it's incoming-to-citer.
        _record_citation(
            db_session,
            citing=citer,
            cited=cited_a,
            edge_type="cites",
            emitter_kind=EMITTER_KIND_USER_DIRECT,
            user_id=admin_user.id,
        )
        # Agent-emitted citation citer → cited_b — same direction
        # (incoming-to-citer) but wrong emitter, should be filtered.
        _record_citation(
            db_session,
            citing=citer,
            cited=cited_b,
            edge_type="quotes_from",
            emitter_kind="agent",
            user_id=admin_user.id,
        )
        # Citation FROM downstream_citer TO citer — opposite
        # direction (downstream_citer cites citer, so the edge is
        # citer→downstream_citer = outgoing from citer). Should be
        # filtered by ``direction=incoming``.
        _record_citation(
            db_session,
            citing=downstream_citer,
            cited=citer,
            edge_type="cites",
            emitter_kind=EMITTER_KIND_USER_DIRECT,
            user_id=admin_user.id,
        )

        res = admin_client.get(
            f"/api/assets/document/{citer.id}/citations",
            params={"direction": "incoming", "emitter_kind": EMITTER_KIND_USER_DIRECT},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert len(body["citations"]) == 1, body
        c = body["citations"][0]
        assert c["direction"] == "incoming"
        assert c["emitter_kind"] == EMITTER_KIND_USER_DIRECT
        # Source asset of the edge is the cited one.
        assert c["other_id"] == str(cited_a.id)

    def test_default_returns_all_citations_both_directions(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
        admin_user: User,
    ) -> None:
        """No query params → every citation in either direction returns."""
        citer = _seed_document(db_session, project, "citer-default.txt")
        cited = _seed_document(db_session, project, "cited-default.txt")
        incoming_from = _seed_document(db_session, project, "incoming-source.txt")

        _record_citation(
            db_session,
            citing=citer,
            cited=cited,
            edge_type="cites",
            emitter_kind=EMITTER_KIND_USER_DIRECT,
            user_id=admin_user.id,
        )
        _record_citation(
            db_session,
            citing=incoming_from,
            cited=citer,
            edge_type="cites",
            emitter_kind="agent",
            user_id=admin_user.id,
        )

        res = admin_client.get(f"/api/assets/document/{citer.id}/citations")
        assert res.status_code == 200, res.text
        body = res.json()
        directions = sorted(c["direction"] for c in body["citations"])
        assert directions == ["incoming", "outgoing"]

    def test_direction_only_filter(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
        admin_user: User,
    ) -> None:
        """``?direction=incoming`` without emitter filter returns every
        edge where this asset is the citer (downstream), regardless
        of ``emitter_kind``."""
        citer = _seed_document(db_session, project, "citer-d.txt")
        cited = _seed_document(db_session, project, "cited-d.txt")
        cited_agent = _seed_document(db_session, project, "cited-agent.txt")

        _record_citation(
            db_session,
            citing=citer,
            cited=cited,
            edge_type="cites",
            emitter_kind=EMITTER_KIND_USER_DIRECT,
            user_id=admin_user.id,
        )
        _record_citation(
            db_session,
            citing=citer,
            cited=cited_agent,
            edge_type="cites",
            emitter_kind="agent",
            user_id=admin_user.id,
        )

        res = admin_client.get(
            f"/api/assets/document/{citer.id}/citations",
            params={"direction": "incoming"},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert len(body["citations"]) == 2
        assert all(c["direction"] == "incoming" for c in body["citations"])

    def test_invalid_direction_value_rejected(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        citer = _seed_document(db_session, project, "citer-bad.txt")
        res = admin_client.get(
            f"/api/assets/document/{citer.id}/citations",
            params={"direction": "sideways"},
        )
        # FastAPI's pattern regex enforces incoming|outgoing only;
        # garbage values must 422 at the framework boundary so the
        # cite-button panel can't silently smuggle through unexpected
        # filter strings.
        assert res.status_code == 422
