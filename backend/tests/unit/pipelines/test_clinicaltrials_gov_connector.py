"""Tests for the ClinicalTrials.gov API v2 connector source."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest

from backend.core.connectors.sources import clinicaltrials_gov as ctg_module
from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.clinicaltrials_gov import (
    ClinicalTrialsGovConfigError,
    ClinicalTrialsGovSource,
    ClinicalTrialsGovStudiesStream,
    _study_to_rows,
)
from backend.core.connectors.sources.registry import SourceRegistry

pytestmark = pytest.mark.unit


def _study(nct_id: str = "NCT00000001") -> dict[str, Any]:
    return {
        "protocolSection": {
            "identificationModule": {
                "nctId": nct_id,
                "briefTitle": "A GLP-1 trial",
                "officialTitle": "A GLP-1 trial official title",
            },
            "statusModule": {
                "overallStatus": "RECRUITING",
                "startDateStruct": {"date": "2026-01-01", "type": "ACTUAL"},
                "primaryCompletionDateStruct": {
                    "date": "2027-01-01",
                    "type": "ESTIMATED",
                },
                "lastUpdatePostDateStruct": {"date": "2026-05-01", "type": "ACTUAL"},
            },
            "sponsorCollaboratorsModule": {
                "leadSponsor": {"name": "Novo Nordisk", "class": "INDUSTRY"},
                "collaborators": [{"name": "Academic Center", "class": "OTHER"}],
            },
            "conditionsModule": {
                "conditions": ["Obesity", "Type 2 Diabetes"],
                "keywords": ["semaglutide"],
            },
            "designModule": {
                "studyType": "INTERVENTIONAL",
                "phases": ["PHASE3"],
                "enrollmentInfo": {"count": 120, "type": "ESTIMATED"},
                "designInfo": {
                    "allocation": "RANDOMIZED",
                    "interventionModel": "PARALLEL",
                    "primaryPurpose": "TREATMENT",
                    "maskingInfo": {"masking": "DOUBLE"},
                },
            },
            "eligibilityModule": {
                "sex": "ALL",
                "minimumAge": "18 Years",
                "maximumAge": "75 Years",
                "stdAges": ["ADULT", "OLDER_ADULT"],
                "healthyVolunteers": False,
                "eligibilityCriteria": "Inclusion criteria...",
            },
            "descriptionModule": {"briefSummary": "Summary"},
            "armsInterventionsModule": {
                "interventions": [
                    {
                        "type": "DRUG",
                        "name": "Semaglutide",
                        "description": "GLP-1 receptor agonist",
                        "armGroupLabels": ["Semaglutide arm"],
                    }
                ]
            },
            "outcomesModule": {
                "primaryOutcomes": [
                    {
                        "measure": "HbA1c change",
                        "timeFrame": "52 weeks",
                        "description": "Change from baseline",
                    }
                ]
            },
            "contactsLocationsModule": {
                "locations": [
                    {
                        "facility": "University Hospital",
                        "status": "RECRUITING",
                        "city": "Chicago",
                        "state": "Illinois",
                        "country": "United States",
                        "geoPoint": {"lat": 41.88, "lon": -87.63},
                        "contacts": [{"name": "Jane Doe", "role": "CONTACT"}],
                    }
                ]
            },
        }
    }


def _config(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"query_term": "semaglutide"}
    base.update(overrides)
    return base


def _async_collect(agen) -> list[Any]:
    async def runner() -> list[Any]:
        return [r async for r in agen]

    return asyncio.run(runner())


def _patch_clients(monkeypatch: pytest.MonkeyPatch, handler) -> None:
    transport_sync = httpx.MockTransport(handler)
    transport_async = httpx.MockTransport(handler)
    real_sync = httpx.Client.__init__
    real_async = httpx.AsyncClient.__init__

    def _sync_init(self: httpx.Client, *args: Any, **kwargs: Any) -> None:
        kwargs["transport"] = transport_sync
        real_sync(self, *args, **kwargs)

    def _async_init(self: httpx.AsyncClient, *args: Any, **kwargs: Any) -> None:
        kwargs["transport"] = transport_async
        real_async(self, *args, **kwargs)

    monkeypatch.setattr(httpx.Client, "__init__", _sync_init)
    monkeypatch.setattr(httpx.AsyncClient, "__init__", _async_init)


def test_clinicaltrials_gov_is_registered() -> None:
    assert SourceRegistry.get("clinicaltrials_gov") is ClinicalTrialsGovSource


def test_spec_requires_query_and_predicts_tables() -> None:
    spec = ClinicalTrialsGovSource.spec()
    assert spec.connector_type == "clinicaltrials_gov"
    assert spec.config_schema["required"] == ["query_term"]
    assert spec.credentials_schema.get("properties") == {}
    assert ClinicalTrialsGovSource.predict_table_names(
        {"output_prefix": "ClinicalTrials GLP-1"}
    ) == [
        "ClinicalTrials GLP-1 Studies",
        "ClinicalTrials GLP-1 Sponsors",
        "ClinicalTrials GLP-1 Conditions",
        "ClinicalTrials GLP-1 Interventions",
        "ClinicalTrials GLP-1 Outcomes",
        "ClinicalTrials GLP-1 Locations",
    ]


def test_rejects_missing_query() -> None:
    with pytest.raises(ClinicalTrialsGovConfigError, match="query_term"):
        ClinicalTrialsGovSource(credentials={}, config={"query_term": ""})


@pytest.mark.parametrize(
    "field,bad",
    [("max_studies", 0), ("max_studies", 5001), ("page_size", 1001)],
)
def test_rejects_out_of_range_ints(field: str, bad: int) -> None:
    with pytest.raises(ClinicalTrialsGovConfigError, match=field):
        ClinicalTrialsGovSource(credentials={}, config=_config(**{field: bad}))


def test_study_to_rows_normalizes_related_tables() -> None:
    rows = _study_to_rows(
        query_term="semaglutide",
        study=_study("NCT01234567"),
        synced_at="2026-05-27T12:00:00+00:00",
    )
    assert rows is not None
    assert rows["studies"][0]["nct_id"] == "NCT01234567"
    assert rows["studies"][0]["lead_sponsor_name"] == "Novo Nordisk"
    assert rows["studies"][0]["conditions"] == "Obesity; Type 2 Diabetes"
    assert [row["sponsor_role"] for row in rows["sponsors"]] == ["lead", "collaborator"]
    assert rows["conditions"][0]["condition"] == "Obesity"
    assert rows["interventions"][0]["intervention_name"] == "Semaglutide"
    assert rows["outcomes"][0]["measure"] == "HbA1c change"
    assert rows["locations"][0]["latitude"] == 41.88


def test_check_connection_succeeds_with_studies_field(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps({"studies": []}).encode())

    _patch_clients(monkeypatch, handler)
    source = ClinicalTrialsGovSource(credentials={}, config=_config())
    ok, reason = source.check_connection()
    assert ok is True
    assert reason is None


def test_check_connection_reports_400_as_query_problem(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(400, content=b"bad")

    _patch_clients(monkeypatch, handler)
    source = ClinicalTrialsGovSource(credentials={}, config=_config())
    ok, reason = source.check_connection()
    assert ok is False
    assert reason is not None and "query" in reason.lower()


def test_stream_paginates_and_populates_accumulators(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(dict(request.url.params.multi_items()))
        if request.url.params.get("pageToken") == "next":
            body = {"studies": [_study("NCT00000002")]}
        else:
            body = {"studies": [_study("NCT00000001")], "nextPageToken": "next"}
        return httpx.Response(200, content=json.dumps(body).encode())

    _patch_clients(monkeypatch, handler)
    source = ClinicalTrialsGovSource(
        credentials={},
        config=_config(max_studies=2, page_size=1),
    )
    records = _async_collect(
        source.streams()[0].read_records(SyncMode.INCREMENTAL, stream_state=None)
    )

    assert [record.data["nct_id"] for record in records] == ["NCT00000001", "NCT00000002"]
    assert len(source._accumulators["studies"]) == 2
    assert len(source._accumulators["interventions"]) == 2
    assert calls[0]["query.term"] == "semaglutide"
    assert calls[0]["pageSize"] == "1"
    assert calls[1]["pageToken"] == "next"


def test_stream_deduplicates_nct_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        body = {"studies": [_study("NCT00000001"), _study("NCT00000001")]}
        return httpx.Response(200, content=json.dumps(body).encode())

    _patch_clients(monkeypatch, handler)
    source = ClinicalTrialsGovSource(credentials={}, config=_config(max_studies=10))
    records = _async_collect(
        source.streams()[0].read_records(SyncMode.INCREMENTAL, stream_state=None)
    )
    assert [record.data["nct_id"] for record in records] == ["NCT00000001"]
    assert len(source._accumulators["studies"]) == 1


def test_runtime_messages_do_not_echo_query_text(caplog: pytest.LogCaptureFixture) -> None:
    source = ClinicalTrialsGovSource(
        credentials={},
        config=_config(query_term="rare private condition"),
    )
    assert "rare private condition" not in repr(source)

    async def run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _: httpx.Response(500, content=b"bad"))
        ) as client:
            await source._fetch_page(client, page_token=None, page_size=1)

    caplog.set_level("WARNING", logger="backend.core.connectors.sources.clinicaltrials_gov.source")
    asyncio.run(run())

    assert "rare private condition" not in caplog.text
    assert "query_length=22" in caplog.text


def test_categorize_error_maps_config_and_http_errors() -> None:
    request = httpx.Request("GET", ctg_module._CTG_STUDIES_API)
    response = httpx.Response(400, request=request)
    assert (
        ClinicalTrialsGovSource.categorize_error(ClinicalTrialsGovConfigError("bad")).kind
        == "config_invalid"
    )
    assert (
        ClinicalTrialsGovSource.categorize_error(
            httpx.HTTPStatusError("bad", request=request, response=response)
        ).kind
        == "config_invalid"
    )
    assert ClinicalTrialsGovSource.categorize_error(httpx.ConnectError("dns")).kind == "network"


def test_stream_class_metadata() -> None:
    assert ClinicalTrialsGovStudiesStream.state_mode == "internal"
    assert ClinicalTrialsGovStudiesStream.emit_documents is False
    assert ClinicalTrialsGovStudiesStream.cursor_field is None
