"""Tests for the openFDA connector source."""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

import httpx
import pytest
from sqlmodel import Session, select

from backend.core.connectors.security.crypto import encrypt_credentials
from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.openfda import OpenFDAConfigError, OpenFDASource
from backend.core.connectors.sources.registry import SourceRegistry
from backend.models.connectors.configs import ConnectorConfig
from backend.models.tables.data_tables import DataTable
from backend.models.tables.transactions import DataTableTransaction

pytestmark = pytest.mark.unit


def _async_collect(agen) -> list[Any]:
    async def runner() -> list[Any]:
        out = []
        async for record in agen:
            out.append(record)
        return out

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


def _json_response(payload: dict[str, Any], status_code: int = 200) -> httpx.Response:
    return httpx.Response(status_code, content=json.dumps(payload).encode("utf-8"))


def _count_payload() -> dict[str, Any]:
    return {
        "meta": {"last_updated": "2026-04-28"},
        "results": [
            {"term": "NAUSEA", "count": 12084},
            {"term": "VOMITING", "count": 7988},
        ],
    }


def _event_payload() -> dict[str, Any]:
    return {
        "results": [
            {
                "safetyreportid": "1001",
                "safetyreportversion": "1",
                "receivedate": "20260501",
                "serious": "1",
                "occurcountry": "US",
                "patient": {
                    "patientsex": "2",
                    "patientonsetage": "53",
                    "reaction": [
                        {"reactionmeddrapt": "NAUSEA", "reactionoutcome": "1"},
                        {"reactionmeddrapt": "VOMITING", "reactionoutcome": "2"},
                    ],
                    "drug": [
                        {
                            "drugcharacterization": "1",
                            "medicinalproduct": "OZEMPIC",
                            "drugindication": "TYPE 2 DIABETES MELLITUS",
                            "openfda": {
                                "brand_name": ["OZEMPIC"],
                                "substance_name": ["SEMAGLUTIDE"],
                            },
                        }
                    ],
                },
                "primarysource": {"reportercountry": "US", "qualification": "1"},
            }
        ]
    }


def _label_payload() -> dict[str, Any]:
    return {
        "results": [
            {
                "id": "label-1",
                "set_id": "set-1",
                "effective_time": "20260501",
                "boxed_warning": ["Risk warning"],
                "warnings": ["Use with caution"],
                "indications_and_usage": ["Indicated for glycemic control."],
                "openfda": {
                    "application_number": ["NDA209637"],
                    "brand_name": ["OZEMPIC"],
                    "generic_name": ["SEMAGLUTIDE"],
                    "substance_name": ["SEMAGLUTIDE"],
                    "route": ["SUBCUTANEOUS"],
                },
            }
        ]
    }


def _drugsfda_payload() -> dict[str, Any]:
    return {
        "results": [
            {
                "application_number": "NDA209637",
                "sponsor_name": "NOVO NORDISK",
                "products": [
                    {
                        "brand_name": "OZEMPIC",
                        "dosage_form": "SOLUTION",
                        "route": "SUBCUTANEOUS",
                        "active_ingredients": [{"name": "SEMAGLUTIDE"}],
                    }
                ],
                "submissions": [
                    {
                        "submission_type": "SUPPL",
                        "submission_number": "21",
                        "submission_status": "AP",
                        "submission_status_date": "20230922",
                        "submission_class_code_description": "Labeling",
                        "application_docs": [
                            {
                                "id": "75551",
                                "url": "https://www.accessdata.fda.gov/doc.pdf",
                                "title": "Label",
                                "date": "20230922",
                            }
                        ],
                    }
                ],
            }
        ]
    }


def _openfda_handler(captured: list[httpx.Request] | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        if captured is not None:
            captured.append(request)
        path = request.url.path
        if path == "/drug/event.json":
            if request.url.params.get("count"):
                return _json_response(_count_payload())
            return _json_response(_event_payload())
        if path == "/drug/label.json":
            return _json_response(_label_payload())
        if path == "/drug/drugsfda.json":
            return _json_response(_drugsfda_payload())
        return httpx.Response(404, content=b"{}")

    return handler


def _config(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "drugs": ["semaglutide"],
        "count_fields": ["reaction", "serious"],
        "count_limit_per_field": 2,
        "sample_events_per_drug": 1,
        "label_limit_per_drug": 1,
        "drugsfda_limit_per_drug": 1,
        "request_delay_milliseconds": 0,
        "output_table_prefix": "OpenFDA Test",
    }
    base.update(overrides)
    return base


def _connector(db_session: Session, project, config: dict[str, Any]) -> ConnectorConfig:
    connector = ConnectorConfig(
        id=uuid.uuid4(),
        project_id=project.id,
        connector_type="openfda",
        display_name="openFDA GLP-1",
        credentials_encrypted=encrypt_credentials({}),
        status="active",
        config_json=config,
    )
    db_session.add(connector)
    db_session.commit()
    db_session.refresh(connector)
    return connector


def test_registered() -> None:
    assert SourceRegistry.get("openfda") is OpenFDASource


def test_invalid_count_field_raises() -> None:
    with pytest.raises(OpenFDAConfigError, match="unsupported"):
        OpenFDASource({}, _config(count_fields=["reaction", "not_a_facet"]))


def test_predict_table_names() -> None:
    assert OpenFDASource.predict_table_names({"output_table_prefix": "FDA Demo"}) == [
        "FAERS Count Facts - FDA Demo",
        "FAERS Event Samples - FDA Demo",
        "Label Snapshots - FDA Demo",
        "DrugsFDA Submissions - FDA Demo",
    ]


def test_check_connection_uses_optional_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[httpx.Request] = []
    _patch_clients(monkeypatch, _openfda_handler(captured))

    ok, reason = OpenFDASource({"api_key": "test-key"}, _config()).check_connection()

    assert ok is True
    assert reason is None
    assert captured[0].url.params["api_key"] == "test-key"


def test_stream_uses_api_key_without_persisting_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[httpx.Request] = []
    _patch_clients(monkeypatch, _openfda_handler(captured))
    source = OpenFDASource({"api_key": "test-key"}, _config())

    records = _async_collect(source.streams()[0].read_records(SyncMode.INCREMENTAL, None))

    assert captured
    assert all(request.url.params["api_key"] == "test-key" for request in captured)
    source_urls = [str(record.data["source_url"]) for record in records]
    assert source_urls
    assert all("api_key" not in source_url for source_url in source_urls)
    assert all("test-key" not in source_url for source_url in source_urls)


def test_stream_materializes_all_openfda_row_families(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_clients(monkeypatch, _openfda_handler())
    source = OpenFDASource({}, _config())
    stream = source.streams()[0]

    records = _async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))

    table_markers = [record.data["_openfda_table"] for record in records]
    assert table_markers.count("count_facts") == 4
    assert "event_samples" in table_markers
    assert "label_snapshots" in table_markers
    assert "drugsfda_submissions" in table_markers
    assert source._count_rows[0]["term"] == "NAUSEA"
    assert source._event_rows[0]["reaction_terms"] == "NAUSEA; VOMITING"
    assert source._label_rows[0]["brand_names"] == "OZEMPIC"
    assert source._drugsfda_rows[0]["application_number"] == "NDA209637"


def test_count_limit_is_capped_without_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[httpx.Request] = []
    _patch_clients(monkeypatch, _openfda_handler(captured))
    source = OpenFDASource(
        {},
        _config(
            count_fields=["reaction"],
            count_limit_per_field=1000,
            sample_events_per_drug=0,
            label_limit_per_drug=0,
            drugsfda_limit_per_drug=0,
        ),
    )

    _async_collect(source.streams()[0].read_records(SyncMode.INCREMENTAL, stream_state=None))

    count_requests = [request for request in captured if request.url.params.get("count")]
    assert count_requests[0].url.params["limit"] == "500"


def test_finalize_creates_four_tables(
    db_session: Session,
    session_factory,
    project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_clients(monkeypatch, _openfda_handler())
    config = _config()
    connector = _connector(db_session, project, config)
    source = OpenFDASource({}, config)
    stream = source.streams()[0]
    _async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))

    details = source.finalize_sync(
        session_factory=session_factory,
        connector=connector,
        processed_document_ids=[],
    )

    db_session.expire_all()
    tables = db_session.exec(
        select(DataTable).where(DataTable.connector_config_id == connector.id)
    ).all()
    assert {table.display_name for table in tables} == {
        "FAERS Count Facts - OpenFDA Test",
        "FAERS Event Samples - OpenFDA Test",
        "Label Snapshots - OpenFDA Test",
        "DrugsFDA Submissions - OpenFDA Test",
    }
    assert details["openfda"]["row_counts"] == {
        "count_facts": 4,
        "event_samples": 1,
        "label_snapshots": 1,
        "drugsfda_submissions": 1,
    }
    assert len(details["openfda"]["tables"]) == 4


def test_finalize_upsert_uses_bounded_transaction_idempotency_key(
    db_session: Session,
    session_factory,
    project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_clients(monkeypatch, _openfda_handler())
    config = _config(
        output_table_prefix=("OpenFDA GLP-1 Safety Regulatory Batch 001 Enterprise Evidence Atlas")
    )
    connector = _connector(db_session, project, config)

    for _ in range(2):
        source = OpenFDASource({}, config)
        _async_collect(source.streams()[0].read_records(SyncMode.INCREMENTAL, stream_state=None))
        source.finalize_sync(
            session_factory=session_factory,
            connector=connector,
            processed_document_ids=[],
        )

    db_session.expire_all()
    tables = db_session.exec(
        select(DataTable).where(DataTable.connector_config_id == connector.id)
    ).all()
    transactions: list[DataTableTransaction] = []
    for table in tables:
        transactions.extend(
            db_session.exec(
                select(DataTableTransaction).where(DataTableTransaction.datatable_id == table.id)
            ).all()
        )

    assert any(transaction.transaction_type == "upsert" for transaction in transactions)
    assert all(len(transaction.idempotency_key) <= 128 for transaction in transactions)


def test_check_connection_reports_no_matches(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, content=b'{"error":{"code":"NOT_FOUND"}}')

    _patch_clients(monkeypatch, handler)

    ok, reason = OpenFDASource({}, _config()).check_connection()

    assert ok is False
    assert "no adverse-event records" in (reason or "")
