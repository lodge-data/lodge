"""The National Weather Service connector: alerts and zones as table rows."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from backend.core.connectors.sources import SourceRegistry
from backend.core.connectors.sources.nws import (
    ALERTS_URL,
    ZONES_URL,
    NwsConfigError,
    NwsSource,
    alert_row,
    zone_id_from_url,
)

pytestmark = pytest.mark.unit

_POLYGON = {"type": "Polygon", "coordinates": [[[-96, 43], [-95, 43], [-95, 44], [-96, 43]]]}


def _alert(alert_id: str, zones: list[str], *, geometry: dict | None = None) -> dict:
    return {
        "id": alert_id,
        "type": "Feature",
        "geometry": geometry,
        "properties": {
            "id": alert_id,
            "event": "Flood Warning",
            "severity": "Severe",
            "certainty": "Likely",
            "urgency": "Expected",
            "status": "Actual",
            "messageType": "Alert",
            "headline": "Flood Warning issued",
            "areaDesc": "Fremont, IA",
            "effective": "2026-09-16T12:00:00-05:00",
            "expires": "2026-09-16T18:00:00-05:00",
            "affectedZones": [f"{ZONES_URL}/forecast/{zone}" for zone in zones],
            "parameters": {"NWSheadline": ["x"]},
        },
    }


class _FakeResponse:
    def __init__(self, payload: Any) -> None:
        self._payload = payload
        self.status_code = 200

    def raise_for_status(self) -> None:
        return None

    def json(self) -> Any:
        return self._payload


def _fake_client(answers: dict[str, Any], calls: list[tuple[str, dict | None, dict]]) -> type:
    class _FakeClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self.headers = kwargs.get("headers") or {}

        async def __aenter__(self) -> "_FakeClient":
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def request(self, method: str, url: str, **kwargs: Any) -> _FakeResponse:
            assert method == "GET"
            calls.append((url, kwargs.get("params"), dict(self.headers)))
            return _FakeResponse(answers[url])

    return _FakeClient


def _drain(stream: Any) -> list[dict[str, Any]]:
    async def runner() -> list[dict[str, Any]]:
        return [record.data async for record in stream.read_records("full_refresh", None)]

    return asyncio.run(runner())


def test_registers_as_a_table_emitting_row_per_entity_source() -> None:
    assert SourceRegistry.get("nws") is NwsSource
    assert NwsSource.DEFAULT_ENTITY_MODEL == "row_per_entity"
    assert NwsSource.OUTPUT_KINDS == ("tables",)
    spec = NwsSource.spec()
    assert spec.credentials_schema == {"type": "object", "properties": {}}
    assert set(spec.config_schema["properties"]) == {
        "states",
        "zone_types",
        "contact",
        "materialize_tables",
    }
    assert NwsSource.predict_table_names({"states": ["IA"]}) == ["active_alerts", "zones"]
    assert NwsSource.predict_table_names({}) == ["active_alerts"]
    assert NwsSource.predict_table_names({"states": "IA"}) is None


def test_config_is_validated_at_construction() -> None:
    with pytest.raises(NwsConfigError, match="two-letter"):
        NwsSource(credentials={}, config={"states": ["Iowa"]})
    with pytest.raises(NwsConfigError, match="zone_types"):
        NwsSource(credentials={}, config={"states": ["IA"], "zone_types": ["marine"]})
    source = NwsSource(credentials={}, config={"states": [" ia ", "MO", "IA"]})
    assert source._states == ["IA", "MO"]
    assert source._zone_types == ["forecast"]
    assert [s.emit_documents for s in source.streams()] == [False, False]


def test_zone_ids_come_off_their_urls() -> None:
    assert zone_id_from_url(f"{ZONES_URL}/forecast/IAZ001") == "IAZ001"
    assert zone_id_from_url("https://api.weather.gov/zones/county/iac071/") == "IAC071"
    assert zone_id_from_url("not a url ../") is None
    assert zone_id_from_url(None) is None


def test_an_alert_row_flattens_cap_fields_and_keeps_its_polygon_as_text() -> None:
    row = alert_row(_alert("urn:1", ["IAZ001", "IAZ002"], geometry=_POLYGON))
    assert row is not None
    assert row["alert_id"] == "urn:1"
    assert row["severity"] == "Severe"
    assert row["message_type"] == "Alert"
    assert json.loads(row["affected_zone_ids"]) == ["IAZ001", "IAZ002"]
    assert row["affected_zone_count"] == 2
    assert json.loads(row["geom_geojson"]) == _POLYGON
    assert "parameters" not in row
    assert alert_row(_alert("urn:2", []))["geom_geojson"] is None
    assert alert_row({"properties": "junk"}) is None


def test_active_alerts_stream_filters_to_the_configured_states(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, dict | None, dict]] = []
    payload = {"features": [_alert("a", ["IAZ001"]), _alert("b", ["TXZ100"]), _alert("c", [])]}
    monkeypatch.setattr(
        "backend.core.connectors.sources.nws.httpx.AsyncClient",
        _fake_client({ALERTS_URL: payload}, calls),
    )
    source = NwsSource(credentials={}, config={"states": ["IA"]})
    stream = next(s for s in source.streams() if s.name == "active_alerts")
    rows = _drain(stream)
    assert [row["alert_id"] for row in rows] == ["a"]
    assert calls == [(ALERTS_URL, {"status": "actual"}, source.headers())]
    assert source.headers()["User-Agent"].startswith("Lodge")
    assert source.headers()["Accept"] == "application/geo+json"
    assert source._accumulator["active_alerts"] == rows


def test_zones_stream_lists_each_state_then_fetches_every_zone_polygon(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, dict | None, dict]] = []
    listing = {
        "features": [
            {"properties": {"@id": f"{ZONES_URL}/forecast/IAZ001", "id": "IAZ001"}},
            {"properties": {"@id": "https://evil.example/zones/forecast/X", "id": "X"}},
        ]
    }
    detail = {
        "geometry": _POLYGON,
        "properties": {
            "@id": f"{ZONES_URL}/forecast/IAZ001",
            "id": "IAZ001",
            "name": "Lyon",
            "state": "IA",
            "cwa": ["FSD"],
        },
    }
    monkeypatch.setattr(
        "backend.core.connectors.sources.nws.httpx.AsyncClient",
        _fake_client({ZONES_URL: listing, f"{ZONES_URL}/forecast/IAZ001": detail}, calls),
    )
    source = NwsSource(credentials={}, config={"states": ["IA"], "contact": "ops@example.com"})
    stream = next(s for s in source.streams() if s.name == "zones")
    rows = _drain(stream)
    assert len(rows) == 1
    assert rows[0]["zone_id"] == "IAZ001"
    assert rows[0]["name"] == "Lyon"
    assert rows[0]["zone_type"] == "forecast"
    assert rows[0]["forecast_office"] == "FSD"
    assert json.loads(rows[0]["geom_geojson"]) == _POLYGON
    # Only the listing and the one legitimate zone were fetched: the
    # foreign host in the listing was never followed.
    assert [(url, params) for url, params, _ in calls] == [
        (ZONES_URL, {"type": "forecast", "area": "IA"}),
        (f"{ZONES_URL}/forecast/IAZ001", None),
    ]
    assert calls[0][2]["User-Agent"] == "ops@example.com"


def test_zones_stream_is_empty_without_states(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict | None, dict]] = []
    monkeypatch.setattr(
        "backend.core.connectors.sources.nws.httpx.AsyncClient", _fake_client({}, calls)
    )
    source = NwsSource(credentials={}, config={})
    stream = next(s for s in source.streams() if s.name == "zones")
    assert _drain(stream) == []
    assert calls == []


def test_finalize_sync_commits_one_table_per_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    committed: list[dict[str, Any]] = []

    def fake_commit(**kwargs: Any) -> dict[str, Any]:
        committed.append(kwargs)
        return (
            {"id": "t", "rows": len(kwargs["rows"]), "mode": "snapshot"} if kwargs["rows"] else {}
        )

    monkeypatch.setattr("backend.core.connectors.sources.nws.commit_tabular_table", fake_commit)
    source = NwsSource(credentials={}, config={"states": ["IA"]})
    source._accumulator = {"active_alerts": [{"alert_id": "a"}], "zones": []}

    class _Connector:
        id = "c1"

    out = source.finalize_sync(
        session_factory=object, connector=_Connector(), processed_document_ids=[]
    )
    assert [c["source_path"] for c in committed] == ["nws:active_alerts", "nws:zones"]
    assert [c["key_columns"] for c in committed] == [["alert_id"], ["zone_id"]]
    assert out == {"nws": {"tables": [{"id": "t", "rows": 1, "mode": "snapshot"}]}}
    assert source._accumulator == {}
