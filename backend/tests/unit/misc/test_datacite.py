"""Unit tests for DataCite payload builder + client behavior.

Pure tests — no network, no DB. The integration path (endpoint
+ session writes) is covered in the API test file.
"""

from __future__ import annotations

import base64
import uuid

import httpx
import pytest

from backend.models.publishing import (
    CitationCreator,
    CitationMetadata,
    CitationRelatedIdentifier,
)
from backend.modules.publishing.datacite import (
    DataCiteError,
    DataCiteNetworkError,
    DataCiteNotConfiguredError,
    DataCiteResponseError,
    HttpxDataCiteClient,
    build_client_from_settings,
    build_datacite_payload,
)

pytestmark = pytest.mark.unit

_PUB_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")


def _valid_citation(**overrides) -> CitationMetadata:
    base = dict(
        creators=[CitationCreator(name="Jane Doe")],
        title="Sample Dataset",
        publisher="Lodge",
        publication_year=2026,
    )
    base.update(overrides)
    return CitationMetadata(**base)


class TestPayloadRequiredFields:
    def test_minimal_valid_payload(self) -> None:
        body = build_datacite_payload(
            _valid_citation(),
            publication_id=_PUB_ID,
            landing_url="https://ex.org/pub/1",
            prefix="10.5072",
        )
        data = body["data"]
        assert data["type"] == "dois"
        # ``data.id`` must NOT be present — DataCite interprets it
        # as the DOI itself, not an opaque correlation handle. We
        # let DataCite auto-assign the suffix under ``prefix``.
        assert "id" not in data
        attrs = data["attributes"]
        assert attrs["event"] == "publish"
        assert attrs["prefix"] == "10.5072"
        assert attrs["titles"] == [{"title": "Sample Dataset"}]
        assert attrs["publisher"] == "Lodge"
        assert attrs["publicationYear"] == 2026
        assert attrs["url"] == "https://ex.org/pub/1"
        # Default resource type when not set.
        assert attrs["types"] == {"resourceTypeGeneral": "Dataset"}

    def test_missing_creators_raises(self) -> None:
        cite = _valid_citation(creators=[])
        with pytest.raises(DataCiteError, match="creator"):
            build_datacite_payload(cite, publication_id=_PUB_ID, landing_url="u", prefix="10.5072")

    def test_missing_title_raises(self) -> None:
        cite = _valid_citation(title=None)
        with pytest.raises(DataCiteError, match="title"):
            build_datacite_payload(cite, publication_id=_PUB_ID, landing_url="u", prefix="10.5072")

    def test_missing_publication_year_raises(self) -> None:
        cite = _valid_citation(publication_year=None)
        with pytest.raises(DataCiteError, match="publication_year"):
            build_datacite_payload(cite, publication_id=_PUB_ID, landing_url="u", prefix="10.5072")

    def test_publisher_falls_back_to_default(self) -> None:
        cite = _valid_citation(publisher=None)
        body = build_datacite_payload(
            cite,
            publication_id=_PUB_ID,
            landing_url="u",
            prefix="10.5072",
            publisher_default="CustomOrg",
        )
        assert body["data"]["attributes"]["publisher"] == "CustomOrg"


class TestPayloadOptionalFields:
    def test_orcid_renders_as_name_identifier(self) -> None:
        cite = _valid_citation(
            creators=[CitationCreator(name="Jane Doe", orcid="0000-0002-1825-0097")]
        )
        body = build_datacite_payload(
            cite, publication_id=_PUB_ID, landing_url="u", prefix="10.5072"
        )
        creator = body["data"]["attributes"]["creators"][0]
        assert creator["nameIdentifiers"][0] == {
            "nameIdentifier": "0000-0002-1825-0097",
            "nameIdentifierScheme": "ORCID",
            "schemeUri": "https://orcid.org",
        }

    def test_subjects_render_as_subject_objects(self) -> None:
        cite = _valid_citation(subjects=["Biology", "Genomics"])
        body = build_datacite_payload(
            cite, publication_id=_PUB_ID, landing_url="u", prefix="10.5072"
        )
        assert body["data"]["attributes"]["subjects"] == [
            {"subject": "Biology"},
            {"subject": "Genomics"},
        ]

    def test_abstract_renders_as_description(self) -> None:
        cite = _valid_citation(abstract="Long description.")
        body = build_datacite_payload(
            cite, publication_id=_PUB_ID, landing_url="u", prefix="10.5072"
        )
        assert body["data"]["attributes"]["descriptions"] == [
            {"description": "Long description.", "descriptionType": "Abstract"}
        ]

    def test_license_renders_as_rights_list(self) -> None:
        cite = _valid_citation(license="CC-BY-4.0")
        body = build_datacite_payload(
            cite, publication_id=_PUB_ID, landing_url="u", prefix="10.5072"
        )
        assert body["data"]["attributes"]["rightsList"] == [{"rights": "CC-BY-4.0"}]

    def test_resource_type_maps_to_datacite_enum(self) -> None:
        cite = _valid_citation(resource_type="Software")
        body = build_datacite_payload(
            cite, publication_id=_PUB_ID, landing_url="u", prefix="10.5072"
        )
        assert body["data"]["attributes"]["types"] == {"resourceTypeGeneral": "Software"}

    def test_related_identifiers_rendered(self) -> None:
        cite = _valid_citation(
            related_identifiers=[
                CitationRelatedIdentifier(
                    identifier="10.1234/parent",
                    identifier_type="DOI",
                    relation="IsPartOf",
                )
            ]
        )
        body = build_datacite_payload(
            cite, publication_id=_PUB_ID, landing_url="u", prefix="10.5072"
        )
        assert body["data"]["attributes"]["relatedIdentifiers"] == [
            {
                "relatedIdentifier": "10.1234/parent",
                "relatedIdentifierType": "DOI",
                "relationType": "IsPartOf",
            }
        ]


class TestHttpxClientBasicAuth:
    def test_authorization_header_computed_correctly(self) -> None:
        client = HttpxDataCiteClient(
            base_url="https://api.test.datacite.org",
            repository_id="DEMO.REPO",
            password="sentinel-do-not-commit",  # noqa: S106
        )
        expected = base64.b64encode(b"DEMO.REPO:sentinel-do-not-commit").decode()
        # The auth header is pre-computed on construction so tests
        # can assert the exact value without firing a real request.
        assert client._headers["Authorization"] == f"Basic {expected}"
        assert client._headers["Content-Type"] == "application/vnd.api+json"

    def test_trailing_slash_on_base_url_stripped(self) -> None:
        client = HttpxDataCiteClient(
            base_url="https://api.datacite.org/",
            repository_id="R",
            password="p",
        )
        assert client._base_url == "https://api.datacite.org"


class TestHttpxClientRegister:
    def test_success_parses_doi(self, respx_mock) -> None:
        respx_mock.post("https://api.test.datacite.org/dois").mock(
            return_value=httpx.Response(
                201,
                json={
                    "data": {
                        "id": "10.5072/abc123",
                        "type": "dois",
                        "attributes": {"doi": "10.5072/abc123", "state": "findable"},
                    }
                },
            )
        )
        client = HttpxDataCiteClient(
            base_url="https://api.test.datacite.org",
            repository_id="DEMO",
            password="p",
        )
        result = client.register_doi(
            build_datacite_payload(
                _valid_citation(),
                publication_id=_PUB_ID,
                landing_url="u",
                prefix="10.5072",
            )
        )
        assert result.doi == "10.5072/abc123"

    def test_4xx_raises_response_error(self, respx_mock) -> None:
        respx_mock.post("https://api.test.datacite.org/dois").mock(
            return_value=httpx.Response(
                422,
                json={"errors": [{"status": "422", "title": "url is invalid"}]},
            )
        )
        client = HttpxDataCiteClient(
            base_url="https://api.test.datacite.org",
            repository_id="DEMO",
            password="p",
        )
        with pytest.raises(DataCiteResponseError) as exc:
            client.register_doi({"data": {}})
        assert exc.value.status_code == 422
        assert exc.value.errors[0]["title"] == "url is invalid"

    def test_network_failure_raises_network_error_subclass(self, respx_mock) -> None:
        # Network failures must raise DataCiteNetworkError (a
        # DataCiteError subclass) so endpoint error mapping can
        # distinguish "retryable upstream" from "bad payload".
        respx_mock.post("https://api.test.datacite.org/dois").mock(
            side_effect=httpx.ConnectError("connection refused")
        )
        client = HttpxDataCiteClient(
            base_url="https://api.test.datacite.org",
            repository_id="DEMO",
            password="p",
        )
        with pytest.raises(DataCiteNetworkError, match="failed"):
            client.register_doi({"data": {}})

    def test_missing_doi_in_response_raises(self, respx_mock) -> None:
        respx_mock.post("https://api.test.datacite.org/dois").mock(
            return_value=httpx.Response(201, json={"data": {"attributes": {}}})
        )
        client = HttpxDataCiteClient(
            base_url="https://api.test.datacite.org",
            repository_id="DEMO",
            password="p",
        )
        with pytest.raises(DataCiteError, match="missing attributes.doi"):
            client.register_doi({"data": {}})


class TestBuildClientFromSettings:
    class _FakeSettings:
        datacite_enabled: bool = True
        datacite_api_base_url: str = "https://api.test.datacite.org"
        datacite_repository_id: str = "DEMO.REPO"
        datacite_password: str = "sentinel-secret"  # noqa: S105
        datacite_prefix: str = "10.5072"

    def test_disabled_raises_not_configured(self) -> None:
        s = self._FakeSettings()
        s.datacite_enabled = False
        with pytest.raises(DataCiteNotConfiguredError):
            build_client_from_settings(s)

    def test_missing_repo_id_raises_not_configured(self) -> None:
        s = self._FakeSettings()
        s.datacite_repository_id = ""
        with pytest.raises(DataCiteNotConfiguredError):
            build_client_from_settings(s)

    def test_full_config_builds_client(self) -> None:
        client = build_client_from_settings(self._FakeSettings())
        assert isinstance(client, HttpxDataCiteClient)

    def test_error_message_is_generic(self) -> None:
        # The error surfaced to callers must not reveal which
        # specific env var is blank (anti-enumeration). Detailed
        # diagnostics go to the log.
        s = self._FakeSettings()
        s.datacite_password = ""
        with pytest.raises(DataCiteNotConfiguredError) as exc:
            build_client_from_settings(s)
        assert "password" not in str(exc.value).lower()
        assert "DataCite" in str(exc.value)
