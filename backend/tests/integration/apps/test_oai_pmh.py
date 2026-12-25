"""OAI-PMH pure-function and core endpoint integration tests."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.modules.interop.oai_pmh import (
    DC_METADATA_PREFIX,
    decode_resumption_token,
    encode_resumption_token,
    make_identifier,
    parse_identifier,
    parse_oai_datetime,
)
from backend.tests.integration.apps.oai_pmh_test_helpers import (
    OAI_XML_NS,
    make_client,
    parse_xml,
    seed_project,
    seed_publication,
)

pytestmark = pytest.mark.integration


# ---------------------------------------------------------------------------
# Pure functions
# ---------------------------------------------------------------------------


class TestPureFunctions:
    def test_make_identifier_shape(self) -> None:
        pub_id = uuid.UUID("11111111-1111-1111-1111-111111111111")
        assert make_identifier("repo.example.com", pub_id) == (
            "oai:repo.example.com:11111111-1111-1111-1111-111111111111"
        )

    def test_parse_identifier_round_trip(self) -> None:
        pub_id = uuid.UUID("11111111-1111-1111-1111-111111111111")
        ident = make_identifier("repo.example.com", pub_id)
        assert parse_identifier(ident) == pub_id

    def test_parse_identifier_malformed(self) -> None:
        assert parse_identifier("not-an-oai-identifier") is None
        assert parse_identifier("oai:repo:not-a-uuid") is None
        # Missing colons.
        assert parse_identifier("oai:repo") is None

    def test_resumption_token_round_trip(self) -> None:
        token = encode_resumption_token(offset=42, from_="2026-01-01", until="2026-12-31")
        decoded = decode_resumption_token(token)
        assert decoded == (42, "2026-01-01", "2026-12-31")

    def test_resumption_token_tampered(self) -> None:
        # Random base64 garbage isn't a valid token.
        assert decode_resumption_token("AAAAA") is None
        # A token with a negative offset is rejected.
        bad = encode_resumption_token(offset=0, from_=None, until=None)
        # Replace offset to negative via the dict; easier to
        # just construct a bad payload.
        import base64
        import json

        raw = json.dumps({"o": -1, "f": None, "u": None}).encode()
        bad = base64.urlsafe_b64encode(raw).decode().rstrip("=")
        assert decode_resumption_token(bad) is None

    def test_parse_oai_datetime_both_granularities(self) -> None:
        d1 = parse_oai_datetime("2026-04-28")
        assert d1 is not None and d1.year == 2026 and d1.month == 4
        d2 = parse_oai_datetime("2026-04-28T12:34:56Z")
        assert d2 is not None and d2.hour == 12 and d2.minute == 34

    def test_parse_oai_datetime_malformed(self) -> None:
        assert parse_oai_datetime("not-a-date") is None
        assert parse_oai_datetime("2026/04/28") is None
        assert parse_oai_datetime("") is None


# ---------------------------------------------------------------------------
# Endpoint
# ---------------------------------------------------------------------------


class TestEndpoint:
    def test_disabled_returns_404(
        self,
        db_session: Session,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from backend.config import settings

        monkeypatch.setattr(settings, "oai_pmh_enabled", False)
        client = make_client(db_session)
        res = client.get("/api/oai", params={"verb": "Identify"})
        assert res.status_code == 404

    def test_identify_returns_required_fields(self, db_session: Session) -> None:
        client = make_client(db_session)
        res = client.get("/api/oai", params={"verb": "Identify"})
        assert res.status_code == 200
        assert res.headers["content-type"].startswith("application/xml")
        root = parse_xml(res.text)
        identify = root.find("oai:Identify", OAI_XML_NS)
        assert identify is not None
        # Spec-required fields.
        for tag in (
            "repositoryName",
            "baseURL",
            "protocolVersion",
            "earliestDatestamp",
            "deletedRecord",
            "granularity",
        ):
            elem = identify.find(f"oai:{tag}", OAI_XML_NS)
            assert elem is not None, f"missing <{tag}>"
        assert identify.find("oai:protocolVersion", OAI_XML_NS).text == "2.0"  # type: ignore[union-attr]

    def test_unknown_verb_returns_bad_verb(self, db_session: Session) -> None:
        client = make_client(db_session)
        res = client.get("/api/oai", params={"verb": "BogusVerb"})
        assert res.status_code == 200  # Per spec, OAI errors are HTTP 200.
        root = parse_xml(res.text)
        err = root.find("oai:error", OAI_XML_NS)
        assert err is not None
        assert err.attrib["code"] == "badVerb"

    def test_missing_verb_returns_bad_verb(self, db_session: Session) -> None:
        client = make_client(db_session)
        res = client.get("/api/oai")
        assert res.status_code == 200
        root = parse_xml(res.text)
        err = root.find("oai:error", OAI_XML_NS)
        assert err is not None
        assert err.attrib["code"] == "badVerb"

    def test_list_metadata_formats(self, db_session: Session) -> None:
        client = make_client(db_session)
        res = client.get("/api/oai", params={"verb": "ListMetadataFormats"})
        root = parse_xml(res.text)
        fmt = root.find("oai:ListMetadataFormats/oai:metadataFormat", OAI_XML_NS)
        assert fmt is not None
        prefix = fmt.find("oai:metadataPrefix", OAI_XML_NS)
        assert prefix is not None and prefix.text == DC_METADATA_PREFIX

    def test_list_sets_returns_no_set_hierarchy(self, db_session: Session) -> None:
        client = make_client(db_session)
        res = client.get("/api/oai", params={"verb": "ListSets"})
        root = parse_xml(res.text)
        err = root.find("oai:error", OAI_XML_NS)
        assert err is not None
        assert err.attrib["code"] == "noSetHierarchy"

    def test_get_record_unknown_id(self, db_session: Session) -> None:
        client = make_client(db_session)
        res = client.get(
            "/api/oai",
            params={
                "verb": "GetRecord",
                "identifier": "oai:host:00000000-0000-0000-0000-000000000000",
                "metadataPrefix": "oai_dc",
            },
        )
        root = parse_xml(res.text)
        err = root.find("oai:error", OAI_XML_NS)
        assert err is not None
        assert err.attrib["code"] == "idDoesNotExist"

    def test_get_record_missing_args(self, db_session: Session) -> None:
        client = make_client(db_session)
        res = client.get(
            "/api/oai",
            params={"verb": "GetRecord", "identifier": "oai:x:y"},
        )
        root = parse_xml(res.text)
        err = root.find("oai:error", OAI_XML_NS)
        assert err is not None
        assert err.attrib["code"] == "badArgument"

    def test_get_record_unknown_format(self, db_session: Session, admin_user: User) -> None:
        project = seed_project(db_session, admin_user)
        pub = seed_publication(db_session, owner=admin_user, project=project)
        client = make_client(db_session)
        ident = make_identifier("testserver", pub.id)
        res = client.get(
            "/api/oai",
            params={
                "verb": "GetRecord",
                "identifier": ident,
                "metadataPrefix": "marcxml",
            },
        )
        root = parse_xml(res.text)
        err = root.find("oai:error", OAI_XML_NS)
        assert err is not None
        assert err.attrib["code"] == "cannotDisseminateFormat"

    def test_get_record_returns_dc_metadata(self, db_session: Session, admin_user: User) -> None:
        project = seed_project(db_session, admin_user)
        pub = seed_publication(
            db_session,
            owner=admin_user,
            project=project,
            label="Internal Label",
            citation_metadata={
                "title": "Cited Title",
                "creators": [{"name": "Alice"}, {"name": "Bob"}],
                "publisher": "Acme Lab",
                "subjects": ["genomics", "research"],
                "publication_year": 2025,
                "doi": "10.5072/test-doi",
                "license": "CC-BY-4.0",
            },
        )
        client = make_client(db_session)
        ident = make_identifier("testserver", pub.id)
        res = client.get(
            "/api/oai",
            params={
                "verb": "GetRecord",
                "identifier": ident,
                "metadataPrefix": "oai_dc",
            },
        )
        assert res.status_code == 200
        root = parse_xml(res.text)
        record = root.find("oai:GetRecord/oai:record", OAI_XML_NS)
        assert record is not None
        # Header has identifier + datestamp.
        header_id = record.find("oai:header/oai:identifier", OAI_XML_NS)
        assert header_id is not None
        assert header_id.text == ident
        # Metadata holds the Dublin Core block.
        title = record.find("oai:metadata/oai_dc:dc/dc:title", OAI_XML_NS)
        assert title is not None and title.text == "Cited Title"
        creators = record.findall("oai:metadata/oai_dc:dc/dc:creator", OAI_XML_NS)
        assert [c.text for c in creators] == ["Alice", "Bob"]
        subjects = record.findall("oai:metadata/oai_dc:dc/dc:subject", OAI_XML_NS)
        assert {s.text for s in subjects} == {"genomics", "research"}
        identifier = record.find("oai:metadata/oai_dc:dc/dc:identifier", OAI_XML_NS)
        assert identifier is not None
        # DOI canonicalized to https://doi.org/...
        assert identifier.text == "https://doi.org/10.5072/test-doi"
        date = record.find("oai:metadata/oai_dc:dc/dc:date", OAI_XML_NS)
        assert date is not None and date.text == "2025"
        rights = record.find("oai:metadata/oai_dc:dc/dc:rights", OAI_XML_NS)
        assert rights is not None and rights.text == "CC-BY-4.0"

    def test_get_record_personal_blocked(self, db_session: Session, admin_user: User) -> None:
        # Personal publications must NOT surface via OAI-PMH -
        # the endpoint is unauth and meant only for ``org``
        # (publicly published) records.
        project = seed_project(db_session, admin_user)
        pub = seed_publication(
            db_session,
            owner=admin_user,
            project=project,
            visibility="personal",
        )
        client = make_client(db_session)
        ident = make_identifier("testserver", pub.id)
        res = client.get(
            "/api/oai",
            params={
                "verb": "GetRecord",
                "identifier": ident,
                "metadataPrefix": "oai_dc",
            },
        )
        root = parse_xml(res.text)
        err = root.find("oai:error", OAI_XML_NS)
        assert err is not None
        assert err.attrib["code"] == "idDoesNotExist"
