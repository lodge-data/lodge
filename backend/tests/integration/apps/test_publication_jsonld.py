"""Integration tests for schema.org/Dataset JSON-LD on
publications."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.deps import set_session_factory
from backend.api.publications import router as publications_router
from backend.core.auth.base import AuthUser
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.publishing import PublishedDataset
from backend.modules.interop import (
    DATASET_TYPE,
    SCHEMA_ORG_CONTEXT,
    build_dataset_jsonld,
)


def _bind_session(db_session: Session) -> None:
    class _Wrap:
        def __enter__(self_inner) -> Session:
            return db_session

        def __exit__(self_inner, *_args: object) -> None:
            return None

    set_session_factory(lambda: _Wrap())  # type: ignore[arg-type,return-value]


def _make_app(authed_user: User, *, is_admin: bool = True) -> FastAPI:
    """Lightweight test app — bypasses the async-redis-backed
    auth stack that misbehaves across multiple tests sharing a
    class-scoped event loop. Same pattern the admin-endpoint tests
    use."""
    app = FastAPI()
    app.include_router(publications_router, prefix="/api")
    from backend.api.auth import get_current_user

    def _stub_user() -> AuthUser:
        return AuthUser(
            user_id=str(authed_user.id),
            email=authed_user.email,
            display_name=authed_user.email,
            is_admin=is_admin,
            principal_kind="user",
        )

    app.dependency_overrides[get_current_user] = _stub_user
    return app


pytestmark = pytest.mark.integration


def _seed_project(db_session: Session, owner: User) -> Project:
    project = Project(
        id=uuid.uuid4(),
        name="P",
        description="",
        owner_id=owner.id,
    )
    db_session.add(project)
    db_session.commit()
    return project


def _seed_publication(
    db_session: Session,
    *,
    owner: User,
    project: Project,
    label: str = "Test Publication",
    description: str | None = "Some description.",
    citation_metadata: dict | None = None,
    visibility: str = "org",
) -> PublishedDataset:
    pub = PublishedDataset(
        id=uuid.uuid4(),
        project_id=project.id,
        source_type="document_workspace",
        source_id=uuid.uuid4(),
        source_name_at_publish="src",
        published_by=owner.id,
        visibility=visibility,
        label=label,
        description=description,
        payload={},
        citation_metadata=citation_metadata,
    )
    db_session.add(pub)
    db_session.commit()
    return pub


# ---------------------------------------------------------------------------
# build_dataset_jsonld — pure function
# ---------------------------------------------------------------------------


class TestBuildDatasetJsonld:
    def test_required_fields_with_minimal_input(self) -> None:
        # Schema.org requires @context, @type, name, description.
        # Missing citation_metadata still produces a valid object
        # via fallbacks.
        out = build_dataset_jsonld(
            publication_id="abc",
            publication_label="My Publication",
            publication_description=None,
            publication_created_at=datetime(2026, 4, 28, tzinfo=timezone.utc),
        )
        assert out["@context"] == SCHEMA_ORG_CONTEXT
        assert out["@type"] == DATASET_TYPE
        assert out["name"] == "My Publication"
        # Description falls back to a generic from the label.
        assert "My Publication" in out["description"]

    def test_title_overrides_label(self) -> None:
        out = build_dataset_jsonld(
            publication_id="abc",
            publication_label="Internal Label",
            publication_description=None,
            publication_created_at=datetime(2026, 4, 28, tzinfo=timezone.utc),
            citation_metadata={"title": "Cited Title"},
        )
        assert out["name"] == "Cited Title"

    def test_doi_already_url_form_not_double_prefixed(self) -> None:
        # /simplify regression: hand-edited JSONB could land a
        # full URL form. Without the guard the builder would
        # emit ``https://doi.org/https://doi.org/10.x``.
        out = build_dataset_jsonld(
            publication_id="abc",
            publication_label="X",
            publication_description=None,
            publication_created_at=datetime(2026, 4, 28, tzinfo=timezone.utc),
            citation_metadata={"doi": "https://doi.org/10.1234/already-url"},
        )
        assert out["identifier"] == "https://doi.org/10.1234/already-url"

    def test_doi_becomes_https_doi_org_url(self) -> None:
        out = build_dataset_jsonld(
            publication_id="abc",
            publication_label="X",
            publication_description=None,
            publication_created_at=datetime(2026, 4, 28, tzinfo=timezone.utc),
            citation_metadata={"doi": "10.1234/example"},
        )
        # Google Dataset Search prefers full doi.org URL form;
        # storage keeps the bare DOI.
        assert out["identifier"] == "https://doi.org/10.1234/example"

    def test_creators_with_orcid(self) -> None:
        out = build_dataset_jsonld(
            publication_id="abc",
            publication_label="X",
            publication_description=None,
            publication_created_at=datetime(2026, 4, 28, tzinfo=timezone.utc),
            citation_metadata={
                "creators": [
                    {
                        "name": "Alice Researcher",
                        "orcid": "0000-0001-2345-6789",
                    },
                    {"name": "Bob Author"},
                ],
            },
        )
        assert out["creator"] == [
            {
                "@type": "Person",
                "name": "Alice Researcher",
                "sameAs": "https://orcid.org/0000-0001-2345-6789",
            },
            {"@type": "Person", "name": "Bob Author"},
        ]

    def test_publisher_emitted_as_organization(self) -> None:
        out = build_dataset_jsonld(
            publication_id="abc",
            publication_label="X",
            publication_description=None,
            publication_created_at=datetime(2026, 4, 28, tzinfo=timezone.utc),
            citation_metadata={"publisher": "Acme Lab"},
        )
        assert out["publisher"] == {"@type": "Organization", "name": "Acme Lab"}

    def test_license_short_id_expanded_to_url(self) -> None:
        out = build_dataset_jsonld(
            publication_id="abc",
            publication_label="X",
            publication_description=None,
            publication_created_at=datetime(2026, 4, 28, tzinfo=timezone.utc),
            citation_metadata={"license": "CC-BY-4.0"},
        )
        assert out["license"] == "https://creativecommons.org/licenses/by/4.0/"

    def test_license_url_passthrough(self) -> None:
        out = build_dataset_jsonld(
            publication_id="abc",
            publication_label="X",
            publication_description=None,
            publication_created_at=datetime(2026, 4, 28, tzinfo=timezone.utc),
            citation_metadata={
                "license": "https://example.org/some-license",
            },
        )
        assert out["license"] == "https://example.org/some-license"

    def test_license_javascript_scheme_dropped(self) -> None:
        # /security regression: a hand-edited citation with a
        # ``javascript:`` (or ``data:``, ``vbscript:``) license
        # MUST be dropped entirely, not passed through as text.
        # If a discovery indexer renders the license field as a
        # clickable anchor, a ``javascript:alert(1)`` value
        # becomes a live XSS vector on the embedding page.
        for bad in (
            "javascript:alert(1)",
            "data:text/html,<script>alert(1)</script>",
            "vbscript:msgbox(1)",
        ):
            out = build_dataset_jsonld(
                publication_id="abc",
                publication_label="X",
                publication_description=None,
                publication_created_at=datetime(2026, 4, 28, tzinfo=timezone.utc),
                citation_metadata={"license": bad},
            )
            assert "license" not in out, f"non-http(s) license {bad!r} must NOT appear in output"

    def test_license_unknown_short_id_passthrough(self) -> None:
        # Unknown short-ids round-trip as text — schema.org
        # tolerates strings.
        out = build_dataset_jsonld(
            publication_id="abc",
            publication_label="X",
            publication_description=None,
            publication_created_at=datetime(2026, 4, 28, tzinfo=timezone.utc),
            citation_metadata={"license": "Custom-License-1.0"},
        )
        assert out["license"] == "Custom-License-1.0"

    def test_keywords_from_subjects(self) -> None:
        out = build_dataset_jsonld(
            publication_id="abc",
            publication_label="X",
            publication_description=None,
            publication_created_at=datetime(2026, 4, 28, tzinfo=timezone.utc),
            citation_metadata={"subjects": ["genomics", "research"]},
        )
        assert out["keywords"] == ["genomics", "research"]

    def test_keywords_from_datacite_dict_subjects(self) -> None:
        # /simplify regression: DataCite's subjects schema uses
        # ``{"subject": "...", "schemeURI": "..."}`` dicts. An
        # admin pasting from a foreign citation export drops
        # these in. Builder must extract the subject value.
        out = build_dataset_jsonld(
            publication_id="abc",
            publication_label="X",
            publication_description=None,
            publication_created_at=datetime(2026, 4, 28, tzinfo=timezone.utc),
            citation_metadata={
                "subjects": [
                    {"subject": "genomics", "schemeURI": "http://example.org"},
                    "plain string subject",
                ]
            },
        )
        assert out["keywords"] == ["genomics", "plain string subject"]

    def test_date_published_from_year(self) -> None:
        out = build_dataset_jsonld(
            publication_id="abc",
            publication_label="X",
            publication_description=None,
            publication_created_at=datetime(2026, 4, 28, tzinfo=timezone.utc),
            citation_metadata={"publication_year": 2025},
        )
        # Year-only is valid ISO 8601 + accepted by Google.
        assert out["datePublished"] == "2025"

    def test_date_published_falls_back_to_created_at(self) -> None:
        out = build_dataset_jsonld(
            publication_id="abc",
            publication_label="X",
            publication_description=None,
            publication_created_at=datetime(2026, 4, 28, tzinfo=timezone.utc),
        )
        # No publication_year → full ISO timestamp from created_at.
        assert out["datePublished"] == "2026-04-28T00:00:00Z"

    def test_url_minted_when_base_url_present(self) -> None:
        out = build_dataset_jsonld(
            publication_id="abc-123",
            publication_label="X",
            publication_description=None,
            publication_created_at=datetime(2026, 4, 28, tzinfo=timezone.utc),
            base_url="https://lodge.example.org/",
        )
        # Trailing slash on base is stripped before composition.
        assert out["url"] == "https://lodge.example.org/publications/abc-123"

    def test_url_omitted_when_base_url_empty(self) -> None:
        out = build_dataset_jsonld(
            publication_id="abc",
            publication_label="X",
            publication_description=None,
            publication_created_at=datetime(2026, 4, 28, tzinfo=timezone.utc),
            base_url="",
        )
        assert "url" not in out

    def test_dumps_safe_for_embed_escapes_close_script(self) -> None:
        # /security regression: a citation title containing
        # ``</script>`` would otherwise terminate the
        # ``<script type="application/ld+json">`` tag early on
        # the embedding page. The safe-embed helper escapes
        # ``</`` to ``<\/`` so the script block stays intact.
        from backend.modules.interop import dumps_jsonld_safe_for_embed

        # Title carries the offending substring.
        out = build_dataset_jsonld(
            publication_id="abc",
            publication_label="</script><img src=x onerror=alert(1)>",
            publication_description=None,
            publication_created_at=datetime(2026, 4, 28, tzinfo=timezone.utc),
        )
        rendered = dumps_jsonld_safe_for_embed(out)
        # Raw `</script>` must NOT survive — it's a tag-break.
        assert "</script>" not in rendered
        # Forward-slash escape pattern must be present.
        assert "<\\/script>" in rendered

    def test_dumps_safe_for_embed_returns_valid_json(self) -> None:
        # The </ → <\/ swap must keep the result parseable as
        # JSON. Forward-slash escape is RFC 8259 valid.
        import json

        from backend.modules.interop import dumps_jsonld_safe_for_embed

        out = build_dataset_jsonld(
            publication_id="abc",
            publication_label="Title with </script> inside",
            publication_description=None,
            publication_created_at=datetime(2026, 4, 28, tzinfo=timezone.utc),
        )
        rendered = dumps_jsonld_safe_for_embed(out)
        parsed = json.loads(rendered)
        # Round-trip preserves the original (logical) value;
        # only the wire encoding changes.
        assert parsed["name"] == "Title with </script> inside"

    def test_malformed_citation_metadata_falls_back(self) -> None:
        # JSONB drift could land non-string/non-list values.
        # The builder must NOT crash — it produces what it can
        # and omits malformed fields.
        out = build_dataset_jsonld(
            publication_id="abc",
            publication_label="Pub Label",
            publication_description="Pub desc",
            publication_created_at=datetime(2026, 4, 28, tzinfo=timezone.utc),
            citation_metadata={
                "title": 123,  # Not a string.
                "creators": "not-a-list",
                "subjects": [None, 42, "valid"],
                "publisher": "",  # Empty after strip.
                "license": None,
            },
        )
        # Falls back through to publication-level columns.
        assert out["name"] == "Pub Label"
        assert out["description"] == "Pub desc"
        # Bad creators field → no creator key.
        assert "creator" not in out
        # Subjects keeps only the valid string.
        assert out["keywords"] == ["valid"]
        assert "publisher" not in out
        assert "license" not in out


# ---------------------------------------------------------------------------
# Endpoint
# ---------------------------------------------------------------------------


class TestEndpoint:
    def test_returns_jsonld(self, db_session: Session, admin_user: User) -> None:
        project = _seed_project(db_session, admin_user)
        pub = _seed_publication(
            db_session,
            owner=admin_user,
            project=project,
            label="Public Dataset",
            citation_metadata={
                "title": "Cited Title",
                "creators": [{"name": "Alice"}],
                "doi": "10.5072/test-doi",
            },
        )
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.get(f"/api/publications/{pub.id}/jsonld")
        assert res.status_code == 200
        body = res.json()
        assert body["@context"] == SCHEMA_ORG_CONTEXT
        assert body["@type"] == DATASET_TYPE
        assert body["name"] == "Cited Title"
        assert body["identifier"] == "https://doi.org/10.5072/test-doi"
        assert body["creator"][0]["name"] == "Alice"

    def test_response_uses_ld_json_content_type(
        self, db_session: Session, admin_user: User
    ) -> None:
        # /simplify regression: the response MUST be served with
        # the spec-correct ``application/ld+json`` content type
        # so crawlers know to interpret it as linked-data, not
        # generic JSON.
        project = _seed_project(db_session, admin_user)
        pub = _seed_publication(
            db_session,
            owner=admin_user,
            project=project,
            label="X",
        )
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.get(f"/api/publications/{pub.id}/jsonld")
        assert res.status_code == 200
        assert res.headers["content-type"].startswith("application/ld+json")

    def test_unknown_publication_404(self, db_session: Session, admin_user: User) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.get(f"/api/publications/{uuid.uuid4()}/jsonld")
        assert res.status_code == 404

    def test_personal_visibility_blocks_other_user(
        self,
        db_session: Session,
        admin_user: User,
        normal_user: User,
    ) -> None:
        # Project owned by admin; admin publishes a "personal"
        # publication. normal_user — who has no membership in
        # that project — fetches → must 404 (anti-enumeration:
        # verify_project_access trips before the visibility
        # gate, which is sufficient).
        project = _seed_project(db_session, admin_user)
        pub = _seed_publication(
            db_session,
            owner=admin_user,
            project=project,
            visibility="personal",
        )
        _bind_session(db_session)
        client = TestClient(_make_app(normal_user, is_admin=False))
        res = client.get(f"/api/publications/{pub.id}/jsonld")
        assert res.status_code == 404

    def test_jsonld_no_citation_metadata(self, db_session: Session, admin_user: User) -> None:
        project = _seed_project(db_session, admin_user)
        pub = _seed_publication(
            db_session,
            owner=admin_user,
            project=project,
            label="Bare Pub",
            citation_metadata=None,
        )
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.get(f"/api/publications/{pub.id}/jsonld")
        assert res.status_code == 200
        body = res.json()
        # Without citation, the builder falls back to the
        # publication's user-facing fields.
        assert body["name"] == "Bare Pub"
        # No DOI → no identifier key.
        assert "identifier" not in body
