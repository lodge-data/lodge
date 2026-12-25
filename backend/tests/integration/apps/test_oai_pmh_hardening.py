"""OAI-PMH argument validation and output hardening coverage."""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.modules.interop.oai_pmh import make_identifier
from backend.tests.integration.apps.oai_pmh_test_helpers import (
    OAI_XML_NS,
    make_client,
    parse_xml,
    seed_project,
    seed_publication,
)

pytestmark = pytest.mark.integration


class TestHardeningEndpoint:

    def test_unknown_argument_for_verb(self, db_session: Session) -> None:
        client = make_client(db_session)
        res = client.get(
            "/api/oai",
            params={"verb": "Identify", "identifier": "x"},
        )
        root = parse_xml(res.text)
        err = root.find("oai:error", OAI_XML_NS)
        assert err is not None
        assert err.attrib["code"] == "badArgument"

    def test_bad_verb_request_element_omits_verb_attribute(self, db_session: Session) -> None:
        # /simplify regression: per OAI-PMH spec section 3.2, a bad-verb
        # response's <request> element MUST NOT carry a verb=
        # attribute. Empty-string is not the same as omission
        # and trips strict validators.
        client = make_client(db_session)
        res = client.get("/api/oai", params={"verb": "BogusVerb"})
        # XML check: the <request> tag has no verb= attribute.
        # The text body is enough; re-parse and check attribs.
        root = parse_xml(res.text)
        request_elem = root.find("oai:request", OAI_XML_NS)
        assert request_elem is not None
        assert "verb" not in request_elem.attrib
        # Same for the missing-verb case.
        res2 = client.get("/api/oai")
        root2 = parse_xml(res2.text)
        request_elem2 = root2.find("oai:request", OAI_XML_NS)
        assert request_elem2 is not None
        assert "verb" not in request_elem2.attrib

    def test_oversized_verb_truncated_in_error(self, db_session: Session) -> None:
        # /security regression: an unauth caller sending a 1MB
        # verb= must NOT have it reflected back into a 1MB
        # error response. Reflection is capped at 64 chars.
        client = make_client(db_session)
        big = "X" * 5000
        res = client.get("/api/oai", params={"verb": big})
        # The error message embeds the truncated value; the
        # full response stays small.
        assert len(res.text) < 4000  # << 5000

    def test_oversized_from_datestamp_truncated(self, db_session: Session) -> None:
        client = make_client(db_session)
        big = "Y" * 5000
        res = client.get(
            "/api/oai",
            params={
                "verb": "ListIdentifiers",
                "metadataPrefix": "oai_dc",
                "from": big,
            },
        )
        assert len(res.text) < 4000

    def test_abstract_truncated_at_render_cap(self, db_session: Session, admin_user: User) -> None:
        # /simplify regression: ABSTRACT_RENDER_CAP must be
        # enforced. A 12k-char abstract should land at 8000
        # chars + ellipsis in the response.
        from backend.modules.interop.oai_pmh import ABSTRACT_RENDER_CAP

        project = seed_project(db_session, admin_user)
        long_abstract = "A" * 12000
        pub = seed_publication(
            db_session,
            owner=admin_user,
            project=project,
            citation_metadata={"abstract": long_abstract},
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
        desc = root.find(
            "oai:GetRecord/oai:record/oai:metadata/oai_dc:dc/dc:description",
            OAI_XML_NS,
        )
        assert desc is not None
        assert desc.text is not None
        # Length capped + ellipsis appended.
        assert len(desc.text) == ABSTRACT_RENDER_CAP
        assert desc.text.endswith("\u2026")

    def test_xml_escaping_of_field_values(self, db_session: Session, admin_user: User) -> None:
        # /security: a publication label containing < or & must
        # NOT break the XML output. ElementTree.fromstring will
        # raise on malformed XML, so the parse passing is the
        # assertion.
        project = seed_project(db_session, admin_user)
        pub = seed_publication(
            db_session,
            owner=admin_user,
            project=project,
            label="Title with <tag> and & ampersand",
            citation_metadata={
                "title": 'Quoted "title" with </record> embedded',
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
        root = parse_xml(res.text)  # If escaping is broken, ET.fromstring raises.
        title = root.find(
            "oai:GetRecord/oai:record/oai:metadata/oai_dc:dc/dc:title",
            OAI_XML_NS,
        )
        assert title is not None
        assert title.text == 'Quoted "title" with </record> embedded'
