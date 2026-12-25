"""OAI-PMH list, filter, and paging endpoint coverage."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.tests.integration.apps.oai_pmh_test_helpers import (
    OAI_XML_NS,
    make_client,
    parse_xml,
    seed_project,
    seed_publication,
)

pytestmark = pytest.mark.integration


class TestListEndpoint:
    def test_list_records_no_match(self, db_session: Session) -> None:
        client = make_client(db_session)
        res = client.get(
            "/api/oai",
            params={"verb": "ListRecords", "metadataPrefix": "oai_dc"},
        )
        root = parse_xml(res.text)
        err = root.find("oai:error", OAI_XML_NS)
        assert err is not None
        assert err.attrib["code"] == "noRecordsMatch"

    def test_list_identifiers_returns_headers_only(
        self, db_session: Session, admin_user: User
    ) -> None:
        project = seed_project(db_session, admin_user)
        for n in range(3):
            seed_publication(
                db_session,
                owner=admin_user,
                project=project,
                label=f"Pub {n}",
            )
        client = make_client(db_session)
        res = client.get(
            "/api/oai",
            params={"verb": "ListIdentifiers", "metadataPrefix": "oai_dc"},
        )
        root = parse_xml(res.text)
        list_ids = root.find("oai:ListIdentifiers", OAI_XML_NS)
        assert list_ids is not None
        headers = list_ids.findall("oai:header", OAI_XML_NS)
        assert len(headers) == 3
        # ListIdentifiers MUST NOT include metadata.
        assert list_ids.find("oai:record/oai:metadata", OAI_XML_NS) is None

    def test_archived_publications_hidden(self, db_session: Session, admin_user: User) -> None:
        project = seed_project(db_session, admin_user)
        seed_publication(
            db_session,
            owner=admin_user,
            project=project,
            label="Live",
        )
        seed_publication(
            db_session,
            owner=admin_user,
            project=project,
            label="Archived",
            archived=True,
        )
        client = make_client(db_session)
        res = client.get(
            "/api/oai",
            params={"verb": "ListRecords", "metadataPrefix": "oai_dc"},
        )
        root = parse_xml(res.text)
        records = root.findall(
            "oai:ListRecords/oai:record/oai:metadata/oai_dc:dc/dc:title",
            OAI_XML_NS,
        )
        titles = {r.text for r in records}
        assert "Live" in titles
        assert "Archived" not in titles

    def test_date_range_filter(self, db_session: Session, admin_user: User) -> None:
        project = seed_project(db_session, admin_user)
        old = seed_publication(
            db_session,
            owner=admin_user,
            project=project,
            label="Old",
            created_at=datetime(2020, 1, 1, tzinfo=timezone.utc),
        )
        new = seed_publication(
            db_session,
            owner=admin_user,
            project=project,
            label="New",
            created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        )
        # Direct DB modify because TimestampMixin auto-stamps.
        db_session.refresh(old)
        db_session.refresh(new)
        old.created_at = datetime(2020, 1, 1, tzinfo=timezone.utc)
        new.created_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
        db_session.add(old)
        db_session.add(new)
        db_session.commit()

        client = make_client(db_session)
        res = client.get(
            "/api/oai",
            params={
                "verb": "ListIdentifiers",
                "metadataPrefix": "oai_dc",
                "from": "2025-01-01",
            },
        )
        root = parse_xml(res.text)
        idents = root.findall("oai:ListIdentifiers/oai:header/oai:identifier", OAI_XML_NS)
        ident_strs = {i.text for i in idents}
        assert any(str(new.id) in (s or "") for s in ident_strs)
        assert not any(str(old.id) in (s or "") for s in ident_strs)

    def test_resumption_token_paging(
        self, db_session: Session, admin_user: User, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Drop the page cap to force paging without seeding 100+
        # rows.
        import backend.api.oai_pmh as endpoint_mod

        monkeypatch.setattr(endpoint_mod, "PAGE_SIZE", 2)

        project = seed_project(db_session, admin_user)
        # Seed 3 publications: page 1 gives 2 + a token,
        # page 2 yields 1 + the empty terminator.
        for n in range(3):
            seed_publication(
                db_session,
                owner=admin_user,
                project=project,
                label=f"Pub {n}",
            )
        client = make_client(db_session)
        res = client.get(
            "/api/oai",
            params={"verb": "ListIdentifiers", "metadataPrefix": "oai_dc"},
        )
        root = parse_xml(res.text)
        token_elem = root.find("oai:ListIdentifiers/oai:resumptionToken", OAI_XML_NS)
        assert token_elem is not None
        assert token_elem.text  # Page 1 carries the next token.

        # Page 2: pass the token + verb only (rule: token is
        # exclusive of other args).
        res2 = client.get(
            "/api/oai",
            params={
                "verb": "ListIdentifiers",
                "resumptionToken": token_elem.text,
            },
        )
        root2 = parse_xml(res2.text)
        # Page 2 carries the empty-text terminator.
        token_elem2 = root2.find("oai:ListIdentifiers/oai:resumptionToken", OAI_XML_NS)
        assert token_elem2 is not None
        assert token_elem2.text in (None, "")

    def test_resumption_token_not_combinable(self, db_session: Session) -> None:
        client = make_client(db_session)
        res = client.get(
            "/api/oai",
            params={
                "verb": "ListIdentifiers",
                "resumptionToken": "abcd",
                "from": "2026-01-01",
            },
        )
        root = parse_xml(res.text)
        err = root.find("oai:error", OAI_XML_NS)
        assert err is not None
        assert err.attrib["code"] == "badArgument"

    def test_bad_resumption_token(self, db_session: Session) -> None:
        client = make_client(db_session)
        res = client.get(
            "/api/oai",
            params={
                "verb": "ListIdentifiers",
                "resumptionToken": "totally-not-a-valid-token",
            },
        )
        root = parse_xml(res.text)
        err = root.find("oai:error", OAI_XML_NS)
        assert err is not None
        assert err.attrib["code"] == "badResumptionToken"
