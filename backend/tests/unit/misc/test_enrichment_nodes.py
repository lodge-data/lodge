from __future__ import annotations

import uuid
from contextlib import nullcontext
from datetime import datetime, timezone
from typing import Any

import pytest

import backend.modules.managed_pipelines.enrichment_runtime as enrichment_runtime
from backend.config import settings
from backend.core.web_search import WebSearchConfigurationError
from backend.models.pipelines.enums import ManagedPipelineNodeType
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.modules.managed_pipelines import upstream_rows
from backend.modules.managed_pipelines.enrichment_providers import (
    EnrichmentAuthError,
    EnrichmentProviderError,
    GeocodeResult,
    WebSearchResult,
)
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.geocoding import (
    GeocodingCancelled,
    GeocodingResolution,
)
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.nodes.registry import list_node_definitions


class _RecordingSession:
    def __init__(self) -> None:
        self.added: list[Any] = []
        self.flush_count = 0
        self.commit_count = 0

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    def flush(self) -> None:
        self.flush_count += 1

    def commit(self) -> None:
        self.commit_count += 1


def _run_node(node_key: str, node_type: str) -> ManagedPipelineRunNode:
    return ManagedPipelineRunNode(
        id=uuid.uuid4(),
        tenant_id=None,
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        node_key=node_key,
        node_type=node_type,
    )


def _upstream_node(rows: list[dict[str, Any]]) -> ManagedPipelineRunNode:
    upstream = _run_node("select_rows", ManagedPipelineNodeType.ONTOLOGY_QUERY.value)
    upstream.output_assets = [
        {
            "asset_kind": "primitive_asset_bundle",
            "role": "ontology_entities",
            "rows": rows,
            "row_count": len(rows),
        }
    ]
    return upstream


def _dispatch(
    node_type: str,
    config: dict[str, Any],
    rows: list[dict[str, Any]],
) -> ManagedPipelineRunNode:
    session = _RecordingSession()
    run_node = _run_node("enrich_rows", node_type)
    definition_node = ExecutionNode(
        node_key="enrich_rows",
        node_type=node_type,
        config=config,
        dependencies=[{"node_key": "select_rows"}],
        enabled=True,
    )
    enrichment_runtime.dispatch_enrichment_node(
        session,  # type: ignore[arg-type]
        definition_node=definition_node,
        run_node=run_node,
        run_nodes={"select_rows": _upstream_node(rows)},
        now=datetime.now(timezone.utc),
    )
    assert session.added and all(item is run_node for item in session.added)
    return run_node


class _FakeGeocoder:
    calls: list[str] = []
    results: dict[str, GeocodeResult | None] = {}
    error_queries: set[str] = set()

    def __init__(self, **_kwargs: Any) -> None:
        pass

    def geocode(self, query: str) -> GeocodeResult | None:
        type(self).calls.append(query)
        if query in type(self).error_queries:
            raise EnrichmentProviderError("geocoding provider timed out")
        return type(self).results.get(query)


@pytest.fixture(autouse=True)
def readable_upstream(monkeypatch: pytest.MonkeyPatch) -> None:
    """The recording session holds no run, so its reads need no access check."""
    monkeypatch.setattr(upstream_rows, "_node_reader", lambda session, _node: nullcontext(session))
    monkeypatch.setattr(upstream_rows, "_require_snapshot", lambda *_args: None)


@pytest.fixture()
def fake_geocoder(monkeypatch: pytest.MonkeyPatch) -> type[_FakeGeocoder]:
    _FakeGeocoder.calls = []
    _FakeGeocoder.results = {}
    _FakeGeocoder.error_queries = set()

    def resolve(_session: Any, **kwargs: Any) -> GeocodingResolution:
        outcomes: dict[str, GeocodeResult | None | EnrichmentProviderError] = {}
        for query in dict.fromkeys(kwargs["queries"]):
            if not query:
                continue
            should_cancel = kwargs.get("should_cancel")
            if should_cancel is not None and should_cancel():
                raise GeocodingCancelled
            try:
                outcomes[query] = _FakeGeocoder().geocode(query)
            except EnrichmentProviderError as exc:
                outcomes[query] = exc
        return GeocodingResolution(
            provider="test",
            outcomes=outcomes,
            cache_hits=0,
            provider_requests=len(outcomes),
        )

    monkeypatch.setattr(enrichment_runtime, "resolve_geocoding_queries", resolve)
    return _FakeGeocoder


class _FakeEnricher:
    calls: list[tuple[str, int]] = []
    results: dict[str, list[WebSearchResult]] = {}
    error_queries: set[str] = set()
    auth_error: bool = False
    config_error: bool = False

    def __init__(self, **_kwargs: Any) -> None:
        pass

    def search(self, query: str, *, num_results: int) -> list[WebSearchResult]:
        type(self).calls.append((query, num_results))
        if type(self).auth_error:
            raise EnrichmentAuthError("web enrichment provider rejected the API key with HTTP 401")
        if type(self).config_error:
            raise WebSearchConfigurationError("search instance unavailable")
        if query in type(self).error_queries:
            raise EnrichmentProviderError("web enrichment provider timed out")
        return type(self).results.get(query, [])


@pytest.fixture()
def fake_enricher(monkeypatch: pytest.MonkeyPatch) -> type[_FakeEnricher]:
    _FakeEnricher.calls = []
    _FakeEnricher.results = {}
    _FakeEnricher.error_queries = set()
    _FakeEnricher.auth_error = False
    _FakeEnricher.config_error = False

    def build(provider: str) -> _FakeEnricher:
        assert provider in {"ddgs", "searxng", "exa"}
        return _FakeEnricher()

    monkeypatch.setattr(enrichment_runtime, "_build_web_searcher", build)
    monkeypatch.setattr(settings, "web_search_default_provider", "ddgs")
    monkeypatch.setattr(
        enrichment_runtime,
        "emit_node_progress_isolated",
        lambda **_kwargs: None,
    )
    monkeypatch.setattr(
        enrichment_runtime,
        "is_run_cancel_requested",
        lambda _run_id: False,
    )
    return _FakeEnricher


def test_enrichment_node_definitions_registered() -> None:
    by_key = {definition.key: definition for definition in list_node_definitions()}

    geocode = by_key["enrich:geocode"]
    assert geocode.node_type == ManagedPipelineNodeType.GEOCODE.value
    assert geocode.category == "operation"
    assert geocode.label == "Geocode"
    assert geocode.icon == "nominatim"
    assert geocode.runtime_handler == "geocode"
    assert [(p.key, p.asset_kind, p.required) for p in geocode.input_ports] == [
        ("rows", "primitive_asset_bundle", False)
    ]
    assert [(p.key, p.asset_kind) for p in geocode.output_ports] == [
        ("rows", "primitive_asset_bundle")
    ]

    web = by_key["enrich:web"]
    assert web.node_type == ManagedPipelineNodeType.WEB_ENRICH.value
    assert web.category == "operation"
    assert web.label == "Web enrichment"
    assert web.icon == "compass"
    assert web.runtime_handler == "web_enrich"
    assert web.executable_required_config == frozenset({"query_template"})
    assert web.default_config["provider"] == "ddgs"
    assert web.draft_config_schema["properties"]["provider"]["enum"] == ["ddgs", "searxng", "exa"]
    assert web.default_config["concurrency"] == 4
    assert "static_input_assets" in web.optional_config
    assert [(p.key, p.asset_kind, p.required) for p in web.input_ports] == [
        ("rows", "primitive_asset_bundle", False)
    ]
    assert [(p.key, p.asset_kind) for p in web.output_ports] == [("rows", "primitive_asset_bundle")]


def test_geocode_adds_prefixed_columns_and_dedupes_lookups(
    fake_geocoder: type[_FakeGeocoder],
) -> None:
    fake_geocoder.results = {
        "233 S Wacker Dr": GeocodeResult(
            latitude=41.8789,
            longitude=-87.6359,
            display_name="Willis Tower, Chicago",
        )
    }

    run_node = _dispatch(
        ManagedPipelineNodeType.GEOCODE.value,
        {"address_field": "address", "output_prefix": "geo_"},
        [
            {"name": "HQ", "address": "233 S Wacker Dr"},
            {"name": "HQ duplicate", "address": "233 S Wacker Dr"},
        ],
    )

    assert run_node.status == "succeeded"
    rows = run_node.output_assets[0]["rows"]
    assert rows[0] == {
        "name": "HQ",
        "address": "233 S Wacker Dr",
        "geo_latitude": 41.8789,
        "geo_longitude": -87.6359,
        "geo_display_name": "Willis Tower, Chicago",
    }
    assert rows[1]["name"] == "HQ duplicate"
    assert rows[1]["geo_latitude"] == 41.8789
    # The duplicate address must reuse the first lookup.
    assert fake_geocoder.calls == ["233 S Wacker Dr"]
    assert run_node.counts == {
        "rows": 2,
        "geocoded": 2,
        "no_match": 0,
        "skipped_no_address": 0,
        "row_errors": 0,
        "unique_queries": 1,
        "cache_hits": 0,
        "provider_requests": 1,
    }
    assert run_node.output_assets[0]["role"] == "geocoded_rows"


def test_geocode_persists_running_state_before_provider_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _RecordingSession()
    run_node = _run_node("enrich_rows", ManagedPipelineNodeType.GEOCODE.value)
    definition_node = ExecutionNode(
        node_key="enrich_rows",
        node_type=ManagedPipelineNodeType.GEOCODE.value,
        config={"address_field": "address"},
        dependencies=[{"node_key": "select_rows"}],
        enabled=True,
    )

    def resolve(_session: Any, **kwargs: Any) -> GeocodingResolution:
        assert run_node.status == "running"
        assert session.flush_count == 1
        assert session.commit_count == 1
        return GeocodingResolution(
            provider="test",
            outcomes={query: None for query in kwargs["queries"]},
            cache_hits=0,
            provider_requests=1,
        )

    monkeypatch.setattr(
        enrichment_runtime,
        "resolve_geocoding_queries",
        resolve,
    )

    enrichment_runtime.dispatch_enrichment_node(
        session,  # type: ignore[arg-type]
        definition_node=definition_node,
        run_node=run_node,
        run_nodes={"select_rows": _upstream_node([{"address": "Chicago"}])},
        now=datetime.now(timezone.utc),
    )

    assert run_node.status == "succeeded"
    assert session.commit_count == 1


def test_geocode_checks_cancellation_between_rows(
    fake_geocoder: type[_FakeGeocoder],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    checks = iter([False, True])
    monkeypatch.setattr(
        enrichment_runtime,
        "is_run_cancel_requested",
        lambda _run_id: next(checks),
    )

    with pytest.raises(ManagedPipelineValidationError, match="cancelled by operator"):
        _dispatch(
            ManagedPipelineNodeType.GEOCODE.value,
            {},
            [{"address": "first"}, {"address": "second"}],
        )

    assert fake_geocoder.calls == ["first"]


def test_geocode_rows_without_address_pass_through_unchanged(
    fake_geocoder: type[_FakeGeocoder],
) -> None:
    run_node = _dispatch(
        ManagedPipelineNodeType.GEOCODE.value,
        {},
        [{"address": ""}, {"name": "no address column"}],
    )

    rows = run_node.output_assets[0]["rows"]
    assert rows == [{"address": ""}, {"name": "no address column"}]
    assert fake_geocoder.calls == []
    assert run_node.counts["skipped_no_address"] == 2
    assert run_node.counts["rows"] == 2


def test_geocode_provider_error_keeps_row_and_records_error(
    fake_geocoder: type[_FakeGeocoder],
) -> None:
    fake_geocoder.error_queries = {"nowhere"}
    fake_geocoder.results = {
        "10 Downing St": GeocodeResult(latitude=51.5034, longitude=-0.1276, display_name=None)
    }

    run_node = _dispatch(
        ManagedPipelineNodeType.GEOCODE.value,
        {},
        [{"address": "nowhere"}, {"address": "10 Downing St"}],
    )

    assert run_node.status == "succeeded"
    rows = run_node.output_assets[0]["rows"]
    assert rows[0]["address"] == "nowhere"
    assert rows[0]["geo_error"] == "geocoding provider timed out"
    assert "geo_latitude" not in rows[0]
    assert rows[1]["geo_latitude"] == 51.5034
    assert run_node.counts["row_errors"] == 1
    assert run_node.counts["geocoded"] == 1
    assert run_node.error_samples[0]["message"] == "geocoding provider timed out"
    assert run_node.error_samples[0]["row_index"] == 0


def test_web_enrich_renders_template_and_attaches_results(
    fake_enricher: type[_FakeEnricher],
) -> None:
    fake_enricher.results = {
        "news about Acme in Chicago": [
            WebSearchResult(
                title="Acme expands",
                url="https://example.com/acme",
                snippet="Acme opened a new office.",
                source_engine="bing",
            ),
            WebSearchResult(
                title="Acme hiring",
                url="https://example.com/acme-jobs",
                snippet="Acme is hiring in Chicago.",
                source_engine="duckduckgo",
            ),
        ]
    }

    run_node = _dispatch(
        ManagedPipelineNodeType.WEB_ENRICH.value,
        {
            "query_template": "news about {company} in {city} {missing_column}",
            "results_per_row": 2,
        },
        [{"company": "Acme", "city": "Chicago"}],
    )

    assert run_node.status == "succeeded"
    # Missing columns render empty; the query is stripped afterwards.
    assert fake_enricher.calls == [("news about Acme in Chicago", 2)]
    row = run_node.output_assets[0]["rows"][0]
    assert row["web_title"] == "Acme expands"
    assert row["web_url"] == "https://example.com/acme"
    assert row["web_snippet"] == "Acme opened a new office."
    assert row["web_source_engine"] == "bing"
    assert row["web_title_2"] == "Acme hiring"
    assert row["web_url_2"] == "https://example.com/acme-jobs"
    assert row["web_snippet_2"] == "Acme is hiring in Chicago."
    assert row["web_source_engine_2"] == "duckduckgo"
    assert row["web_provider"] == "ddgs"
    assert row["web_retrieved_at"]
    assert row["company"] == "Acme"
    assert run_node.counts["enriched"] == 1
    assert run_node.output_assets[0]["role"] == "web_enriched_rows"


def test_web_enrich_hydrates_static_table_rows(
    fake_enricher: type[_FakeEnricher],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_enricher.results = {
        "Maren Quillfeather soccer basketball": [
            WebSearchResult(
                title="Maren Quillfeather - Lakemont Wildcats",
                url="https://www.lakemontathletics.com/sports/roster/maren-quillfeather",
                snippet="Maren Quillfeather appears on the Lakemont roster.",
                source_engine="ddgs:auto",
            )
        ]
    }
    session = _RecordingSession()
    session.get = lambda _model, _id: object()  # type: ignore[attr-defined]
    monkeypatch.setattr(
        enrichment_runtime,
        "function_inputs",
        lambda *_args, **_kwargs: [
            {
                "role": "canonical_source",
                "rows": [
                    {
                        "full_name": "Maren Quillfeather",
                        "athletic_background": "soccer basketball",
                    }
                ],
            }
        ],
    )
    run_node = _run_node("enrich_rows", ManagedPipelineNodeType.WEB_ENRICH.value)
    definition_node = ExecutionNode(
        node_key="enrich_rows",
        node_type=ManagedPipelineNodeType.WEB_ENRICH.value,
        config={
            "query_template": "{full_name} {athletic_background}",
            "static_input_assets": [
                {
                    "role": "canonical_source",
                    "asset_kind": "datatable",
                    "asset_id": str(uuid.uuid4()),
                }
            ],
        },
        dependencies=[],
        enabled=True,
    )

    enrichment_runtime.dispatch_enrichment_node(
        session,  # type: ignore[arg-type]
        definition_node=definition_node,
        run_node=run_node,
        run_nodes={},
        now=datetime.now(timezone.utc),
    )

    assert fake_enricher.calls == [("Maren Quillfeather soccer basketball", 1)]
    assert run_node.output_assets[0]["rows"][0]["web_url"].startswith("https://")


def test_web_enrich_missing_api_key_fails_loud(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "exa_api_key", "")

    with pytest.raises(ManagedPipelineValidationError, match="Admin > Config"):
        _dispatch(
            ManagedPipelineNodeType.WEB_ENRICH.value,
            {"query_template": "about {company}", "provider": "exa"},
            [{"company": "Acme"}],
        )


def test_web_enrich_rejected_api_key_fails_loud(
    fake_enricher: type[_FakeEnricher],
) -> None:
    fake_enricher.auth_error = True

    with pytest.raises(ManagedPipelineValidationError, match="rejected the Exa API key"):
        _dispatch(
            ManagedPipelineNodeType.WEB_ENRICH.value,
            {"query_template": "about {company}", "provider": "exa"},
            [{"company": "Acme"}],
        )


def test_web_enrich_rejects_removed_codex_provider() -> None:
    with pytest.raises(ManagedPipelineValidationError, match="provider must be one of"):
        _dispatch(
            ManagedPipelineNodeType.WEB_ENRICH.value,
            {"query_template": "about {company}", "provider": "codex"},
            [{"company": "Acme"}],
        )


def test_web_enrich_configuration_failure_aborts_batch(
    fake_enricher: type[_FakeEnricher],
) -> None:
    fake_enricher.config_error = True
    with pytest.raises(ManagedPipelineValidationError, match="search instance unavailable"):
        _dispatch(
            ManagedPipelineNodeType.WEB_ENRICH.value,
            {"query_template": "about {company}", "provider": "searxng"},
            [{"company": "Acme"}, {"company": "Beta"}],
        )


def test_web_enrich_per_row_error_continues(
    fake_enricher: type[_FakeEnricher],
) -> None:
    fake_enricher.error_queries = {"Broken"}
    fake_enricher.results = {
        "Acme": [WebSearchResult(title="Acme", url="https://example.com", snippet="ok")]
    }

    run_node = _dispatch(
        ManagedPipelineNodeType.WEB_ENRICH.value,
        {"query_template": "{company}"},
        [{"company": "Broken"}, {"company": "Acme"}, {"company": ""}],
    )

    assert run_node.status == "succeeded"
    rows = run_node.output_assets[0]["rows"]
    assert rows[0]["web_error"] == "web enrichment provider timed out"
    assert rows[0]["web_provider"] == "ddgs"
    assert "web_title" not in rows[0]
    assert rows[1]["web_title"] == "Acme"
    # Empty rendered query is skipped, not sent to the provider.
    assert rows[2] == {"company": ""}
    assert run_node.counts == {
        "rows": 3,
        "enriched": 1,
        "no_results": 0,
        "skipped_empty_query": 1,
        "row_errors": 1,
    }
    assert run_node.error_samples[0]["row_index"] == 0


def test_web_enrich_persists_bounded_progress(
    fake_enricher: type[_FakeEnricher],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    progress: list[dict[str, Any]] = []
    monkeypatch.setattr(
        enrichment_runtime,
        "_WEB_SEARCH_PROGRESS_INTERVAL",
        1,
    )
    monkeypatch.setattr(
        enrichment_runtime,
        "emit_node_progress_isolated",
        lambda **kwargs: progress.append(kwargs),
    )

    run_node = _dispatch(
        ManagedPipelineNodeType.WEB_ENRICH.value,
        {"query_template": "{company}", "concurrency": 2},
        [{"company": "Acme"}, {"company": "Beta"}],
    )

    assert run_node.status == "succeeded"
    assert len(progress) == 2
    assert progress[-1]["counts"] == {
        "queries_total": 2,
        "queries_completed": 2,
        "concurrency": 2,
        "provider": "ddgs",
    }


def test_web_enrich_honors_cancel_before_provider_calls(
    fake_enricher: type[_FakeEnricher],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        enrichment_runtime,
        "is_run_cancel_requested",
        lambda _run_id: True,
    )

    with pytest.raises(ManagedPipelineValidationError, match="cancelled by operator"):
        _dispatch(
            ManagedPipelineNodeType.WEB_ENRICH.value,
            {"query_template": "{company}"},
            [{"company": "Acme"}],
        )

    assert fake_enricher.calls == []
