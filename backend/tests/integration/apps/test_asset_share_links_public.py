"""Integration tests for share links."""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

from backend.tests.integration.apps.asset_share_links_helpers import *  # noqa: F403


# ---------------------------------------------------------------------------
# Public redeem endpoint
# ---------------------------------------------------------------------------


class TestPublicRedeemEndpoint:
    def _public_app(self) -> FastAPI:
        app = FastAPI()
        app.include_router(share_links_public_router, prefix="/api")
        return app

    def test_unauth_redeem_no_password(self, db_session: Session, project: Project) -> None:
        pub = _seed_publication(db_session, project)
        issued = issue_share_link(db_session, asset_kind="published_dataset", asset_id=pub.id)
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(self._public_app())
        res = client.get(f"/api/share-links/{issued.plaintext}")
        assert res.status_code == 200
        body = res.json()
        assert body["asset_kind"] == "published_dataset"
        assert body["label"] == "Share test pub"

    def test_redeem_payload_hydration_failure_returns_service_unavailable(
        self,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        pub = _seed_publication(db_session, project)
        issued = issue_share_link(db_session, asset_kind="published_dataset", asset_id=pub.id)
        db_session.commit()
        _bind_session(db_session)

        def fail_payload(*_args, **_kwargs):
            raise RuntimeError("payload builder failed")

        monkeypatch.setattr("backend.api.share_links.public.build_share_payload", fail_payload)
        client = TestClient(self._public_app())

        res = client.get(f"/api/share-links/{issued.plaintext}")

        assert res.status_code == 503
        assert res.json()["detail"] == "share link payload unavailable"

    def test_unauth_redeem_query_password_ignored_returns_401(
        self, db_session: Session, project: Project
    ) -> None:
        # /security regression: the ``?password=`` query path is
        # NOT supported (URLs land in access logs / browser
        # history). A caller passing the password via the query
        # gets a 401 the same as if they sent no password at all
        # — the query value is silently ignored.
        pub = _seed_publication(db_session, project)
        issued = issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            password="hunter2",
        )
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(self._public_app())
        res = client.get(
            f"/api/share-links/{issued.plaintext}",
            params={"password": "hunter2"},
        )
        assert res.status_code == 401

    def test_unauth_redeem_correct_password_via_header(
        self, db_session: Session, project: Project
    ) -> None:
        # The X-Share-Password header is the ONLY supported
        # path so the password doesn't land in access logs.
        pub = _seed_publication(db_session, project)
        issued = issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            password="hunter2",
        )
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(self._public_app())
        res = client.get(
            f"/api/share-links/{issued.plaintext}",
            headers={"X-Share-Password": "hunter2"},
        )
        assert res.status_code == 200

    def test_unauth_redeem_wrong_password_returns_401(
        self, db_session: Session, project: Project
    ) -> None:
        pub = _seed_publication(db_session, project)
        issued = issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            password="hunter2",
        )
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(self._public_app())
        res = client.get(
            f"/api/share-links/{issued.plaintext}",
            headers={"X-Share-Password": "wrong"},
        )
        assert res.status_code == 401

    def test_unauth_redeem_missing_password_returns_401(
        self, db_session: Session, project: Project
    ) -> None:
        pub = _seed_publication(db_session, project)
        issued = issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            password="hunter2",
        )
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(self._public_app())
        res = client.get(f"/api/share-links/{issued.plaintext}")
        assert res.status_code == 401

    def test_unauth_redeem_unknown_token_404(self, db_session: Session) -> None:
        _bind_session(db_session)
        client = TestClient(self._public_app())
        res = client.get("/api/share-links/exsh_" + ("a" * 48))
        assert res.status_code == 404

    def test_unauth_redeem_expired_404(self, db_session: Session, project: Project) -> None:
        pub = _seed_publication(db_session, project)
        issued = issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            expires_at=datetime.now(timezone.utc) + timedelta(seconds=1),
        )
        db_session.commit()
        row = db_session.get(AssetShareLink, issued.id)
        assert row is not None
        row.expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
        db_session.add(row)
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(self._public_app())
        res = client.get(f"/api/share-links/{issued.plaintext}")
        assert res.status_code == 404

    def test_unauth_redeem_revoked_404(self, db_session: Session, project: Project) -> None:
        pub = _seed_publication(db_session, project)
        issued = issue_share_link(db_session, asset_kind="published_dataset", asset_id=pub.id)
        db_session.commit()
        revoke_share_link(db_session, link_id=issued.id, tenant_id=None)
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(self._public_app())
        res = client.get(f"/api/share-links/{issued.plaintext}")
        assert res.status_code == 404

    def test_unauth_redeem_view_cap_404(self, db_session: Session, project: Project) -> None:
        pub = _seed_publication(db_session, project)
        issued = issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            max_views=1,
        )
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(self._public_app())
        assert client.get(f"/api/share-links/{issued.plaintext}").status_code == 200
        assert client.get(f"/api/share-links/{issued.plaintext}").status_code == 404

    def test_unauth_redeem_does_not_leak_internal_fields(
        self, db_session: Session, project: Project
    ) -> None:
        # /security regression mirrored from the embed-token redeem path.
        pub = _seed_publication(db_session, project)
        issued = issue_share_link(db_session, asset_kind="published_dataset", asset_id=pub.id)
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(self._public_app())
        body = client.get(f"/api/share-links/{issued.plaintext}").json()
        forbidden = {
            "tenant_id",
            "project_id",
            "published_by",
            "visibility",
            "created_by",
            "token_hash",
            "password_hash",
        }
        assert forbidden.isdisjoint(body.keys()), (
            f"share response leaks internal field(s): {forbidden & body.keys()}"
        )

    def test_unauth_redeem_published_dataset_carries_citation_and_provenance(
        self, db_session: Session, project: Project
    ) -> None:
        """A public landing page renders citation, license, and
        provenance in one round trip. The share-redeem endpoint MUST
        surface citation_metadata, source_name_at_publish, source_type,
        published_at, and parent_publication_id (when set) so the
        frontend doesn't need a follow-up authenticated call."""
        parent = _seed_publication(db_session, project)
        # Create a child publication chained off parent + populated
        # with citation metadata so the public landing page can render
        # a complete citation card.
        child = PublishedDataset(
            id=uuid.uuid4(),
            project_id=project.id,
            source_type="document_workspace",
            source_id=None,
            source_name_at_publish="Round 2 coding",
            published_by=project.owner_id,
            visibility="org",
            label="Round 2",
            description="Refined codebook",
            parent_publication_id=parent.id,
            citation_metadata={
                "creators": [{"name": "M. Millbrook"}],
                "publication_year": 2026,
                "publisher": "Lodge",
                "doi": "10.1234/lodge.j06",
                "license": "CC-BY-4.0",
                "subjects": ["qualitative", "coding"],
                "resource_type": "dataset",
            },
        )
        db_session.add(child)
        db_session.commit()
        db_session.refresh(child)

        issued = issue_share_link(db_session, asset_kind="published_dataset", asset_id=child.id)
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(self._public_app())
        res = client.get(f"/api/share-links/{issued.plaintext}")
        assert res.status_code == 200
        body = res.json()

        # Existing fields still present.
        assert body["asset_kind"] == "published_dataset"
        assert body["label"] == "Round 2"
        assert body["description"] == "Refined codebook"

        # Citation/provenance enrichment.
        assert body["source_type"] == "document_workspace"
        assert body["source_name_at_publish"] == "Round 2 coding"
        assert body["citation_metadata"]["doi"] == "10.1234/lodge.j06"
        assert body["citation_metadata"]["license"] == "CC-BY-4.0"
        assert body["citation_metadata"]["creators"][0]["name"] == "M. Millbrook"
        assert body["parent_publication_id"] == str(parent.id)
        assert isinstance(body["created_at"], str)

    def test_unauth_redeem_published_dataset_carries_pinned_version(
        self, db_session: Session, project: Project
    ) -> None:
        """When the publication was pinned to an AssetVersion at
        publish time, the share-redeem response carries the pinned
        version metadata so the landing page can render
        'Version 3, captured 2026-04-19' without a follow-up call.
        Before this enrichment, the pinned-version code path in
        ``_build_share_payload`` had no test coverage."""
        from backend.models.assets.versions import AssetVersion
        from backend.models.documents.workspaces import DocumentWorkspace

        workspace = DocumentWorkspace(
            project_id=project.id, tenant_id=project.tenant_id, name="Round 2 coding"
        )
        db_session.add(workspace)
        db_session.flush()
        version = AssetVersion(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            asset_kind="document_workspace",
            asset_id=workspace.id,
            version_number=3,
            snapshot={"placeholder": True},
            label="round-2-checkpoint",
        )
        db_session.add(version)
        db_session.flush()
        pub = PublishedDataset(
            id=uuid.uuid4(),
            project_id=project.id,
            source_type="document_workspace",
            source_id=None,
            source_name_at_publish="Round 2",
            published_by=project.owner_id,
            visibility="org",
            label="Pinned pub",
            pinned_asset_version_id=version.id,
            pinned_asset_kind="document_workspace",
        )
        db_session.add(pub)
        db_session.commit()

        issued = issue_share_link(db_session, asset_kind="published_dataset", asset_id=pub.id)
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(self._public_app())
        body = client.get(f"/api/share-links/{issued.plaintext}").json()

        pinned = body["pinned_version"]
        assert pinned is not None
        assert pinned["version_id"] == str(version.id)
        assert pinned["version_number"] == 3
        assert pinned["asset_kind"] == "document_workspace"
        assert pinned["label"] == "round-2-checkpoint"
        assert isinstance(pinned["captured_at"], str)

    def test_unauth_redeem_document_does_not_carry_publication_fields(
        self, db_session: Session, project: Project
    ) -> None:
        """For non-publication share targets (document, datatable),
        the new publication-only fields stay None — the slim payload
        is preserved so document shares don't carry irrelevant
        citation slots."""
        doc = _seed_document(db_session, project)
        issued = issue_share_link(db_session, asset_kind="document", asset_id=doc.id)
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(self._public_app())
        body = client.get(f"/api/share-links/{issued.plaintext}").json()

        assert body["asset_kind"] == "document"
        assert body["citation_metadata"] is None
        assert body["source_name_at_publish"] is None
        assert body["source_type"] is None
        assert body["parent_publication_id"] is None
        assert body["pinned_version"] is None
        assert body["created_at"] is None
