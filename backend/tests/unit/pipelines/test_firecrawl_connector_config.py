"""Unit tests for the Firecrawl connector source."""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

from backend.tests.unit.pipelines.firecrawl_connector_helpers import *  # noqa: F403


def test_registry_has_firecrawl() -> None:
    assert SourceRegistry.get("firecrawl") is FirecrawlSource


def test_repr_does_not_leak_credentials() -> None:
    src = FirecrawlSource(credentials=_creds(), config=_scrape_config())
    rendered = repr(src)
    assert "sentinel-string-should-not-appear-in-repr" not in rendered
    assert "operation='scrape'" in rendered


def test_missing_api_key_uses_self_hosted_default() -> None:
    src = FirecrawlSource(credentials={}, config=_scrape_config())
    assert src._api_key == ""
    assert src._base_url == FIRECRAWL_DEFAULT_BASE_URL


def test_blank_api_key_uses_self_hosted_default() -> None:
    src = FirecrawlSource(credentials={"api_key": "   "}, config=_scrape_config())
    assert src._api_key == ""
    assert src._base_url == FIRECRAWL_DEFAULT_BASE_URL


def test_the_deployments_key_only_goes_to_the_deployments_crawler(monkeypatch) -> None:
    monkeypatch.setenv("LODGE_FIRECRAWL_API_KEY", "deployment-key")
    ours = FirecrawlSource(credentials={}, config=_scrape_config())
    assert ours._api_key == "deployment-key"
    elsewhere = {**_scrape_config(), "api_base_url": "https://crawler.example.com"}
    assert FirecrawlSource(credentials={}, config=elsewhere)._api_key == ""
    own = FirecrawlSource(credentials={"api_key": "mine"}, config=_scrape_config())
    assert own._api_key == "mine"


def test_unknown_operation_rejected() -> None:
    with pytest.raises(FirecrawlConfigError, match="operation"):
        FirecrawlSource(
            credentials=_creds(),
            config={"operation": "unknown", "seed_mode": "list", "seed_items": ["x"]},
        )


@pytest.mark.parametrize(
    "op",
    [
        OPERATION_SCRAPE,
        OPERATION_EXTRACT,
        OPERATION_SEARCH,
        OPERATION_MAP,
        OPERATION_CRAWL,
    ],
)
def test_construction_succeeds_for_every_operation(op: str) -> None:
    cfg = {
        "operation": op,
        "seed_mode": "list",
        "seed_items": ["https://example.com"] if op != OPERATION_SEARCH else ["claude code"],
    }
    if op == OPERATION_EXTRACT:
        cfg["extraction_schema"] = json.dumps(_extract_schema())
        cfg["self_hosted_native_extraction_enabled"] = True
    src = FirecrawlSource(credentials=_creds(), config=cfg)
    assert src._operation == op


def test_seed_mode_required() -> None:
    with pytest.raises(FirecrawlConfigError, match="seed_mode"):
        FirecrawlSource(credentials=_creds(), config={"operation": "scrape"})


def test_seed_mode_list_requires_non_empty_items() -> None:
    with pytest.raises(FirecrawlConfigError, match="seed_items"):
        FirecrawlSource(
            credentials=_creds(),
            config={"operation": "scrape", "seed_mode": "list", "seed_items": []},
        )


def test_seed_mode_list_scrape_rejects_non_http() -> None:
    with pytest.raises(FirecrawlConfigError, match="http"):
        FirecrawlSource(
            credentials=_creds(),
            config={
                "operation": "scrape",
                "seed_mode": "list",
                "seed_items": ["ftp://example.com"],
            },
        )


def test_seed_mode_list_search_accepts_free_form_queries() -> None:
    src = FirecrawlSource(
        credentials=_creds(),
        config={
            "operation": "search",
            "seed_mode": "list",
            "seed_items": ["plain text query, not a url"],
        },
    )
    assert src._configured_items == ["plain text query, not a url"]


def test_seed_mode_datatable_requires_id_and_column() -> None:
    with pytest.raises(FirecrawlConfigError, match="seed_datatable_id"):
        FirecrawlSource(
            credentials=_creds(),
            config={
                "operation": "scrape",
                "seed_mode": "datatable",
                "seed_column": "url",
            },
        )
    with pytest.raises(FirecrawlConfigError, match="seed_column"):
        FirecrawlSource(
            credentials=_creds(),
            config={
                "operation": "scrape",
                "seed_mode": "datatable",
                "seed_datatable_id": str(uuid.uuid4()),
            },
        )


def test_search_datatable_can_use_query_template_without_seed_column() -> None:
    src = FirecrawlSource(
        credentials=_creds(),
        config={
            "operation": "search",
            "seed_mode": "datatable",
            "seed_datatable_id": str(uuid.uuid4()),
            "query_template": "{full_name} {company} {city} LinkedIn",
        },
    )

    assert src._seed_column is None
    assert src._query_template == "{full_name} {company} {city} LinkedIn"


def test_seed_mode_datatable_validates_uuid() -> None:
    with pytest.raises(FirecrawlConfigError, match="UUID"):
        FirecrawlSource(
            credentials=_creds(),
            config={
                "operation": "scrape",
                "seed_mode": "datatable",
                "seed_datatable_id": "not-a-uuid",
                "seed_column": "url",
            },
        )


def test_base_url_default_and_trailing_slash_normalized() -> None:
    a = FirecrawlSource(credentials=_creds(), config=_scrape_config())
    assert a._base_url == FIRECRAWL_DEFAULT_BASE_URL
    b = FirecrawlSource(
        credentials=_creds(),
        config=_scrape_config(api_base_url="https://firecrawl.example:3002/"),
    )
    assert b._base_url == "https://firecrawl.example:3002"


def test_self_hosted_default_allows_blank_api_key() -> None:
    source = FirecrawlSource(credentials={}, config=_scrape_config())
    assert "Authorization" not in source._auth_headers()


def test_saas_requires_api_key() -> None:
    with pytest.raises(FirecrawlConfigError, match="SaaS requires"):
        FirecrawlSource(
            credentials={},
            config=_scrape_config(api_base_url="https://api.firecrawl.dev"),
        )


def test_self_hosted_extract_requires_confirmed_native_provider() -> None:
    with pytest.raises(FirecrawlConfigError, match="build-mode agent task"):
        FirecrawlSource(
            credentials=_creds(),
            config=_extract_config(self_hosted_native_extraction_enabled=False),
        )


def test_cloud_extract_uses_managed_provider_without_self_hosted_flag() -> None:
    source = FirecrawlSource(
        credentials=_creds(),
        config=_extract_config(
            api_base_url="https://api.firecrawl.dev",
            self_hosted_native_extraction_enabled=False,
        ),
    )

    assert source._operation == OPERATION_EXTRACT


def test_base_url_rejects_non_http_scheme() -> None:
    with pytest.raises(FirecrawlConfigError, match="api_base_url"):
        FirecrawlSource(
            credentials=_creds(),
            config=_scrape_config(api_base_url="firecrawl.example.com"),
        )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("request_timeout_seconds", 1),
        ("request_timeout_seconds", 10_000),
        ("search_limit", 0),
        ("search_limit", 100),
        ("map_limit", 0),
        ("crawl_limit", 0),
        ("crawl_max_depth", 0),
        ("crawl_max_wait_seconds", 10),
        ("crawl_max_wait_seconds", 10_000),
        ("crawl_poll_interval_seconds", 0),
    ],
)
def test_bounded_int_fields_reject_out_of_range(field: str, value: int) -> None:
    cfg = _scrape_config()
    cfg[field] = value
    with pytest.raises(FirecrawlConfigError, match=field):
        FirecrawlSource(credentials=_creds(), config=cfg)


@pytest.mark.parametrize(
    ("op", "expected"),
    [
        (OPERATION_SCRAPE, "firecrawl_scrapes"),
        (OPERATION_EXTRACT, "firecrawl_extractions"),
        (OPERATION_SEARCH, "firecrawl_search_results"),
        (OPERATION_MAP, "firecrawl_site_maps"),
        (OPERATION_CRAWL, "firecrawl_crawl_results"),
    ],
)
def test_output_table_name_defaults_per_operation(op: str, expected: str) -> None:
    items = ["https://example.com"] if op != OPERATION_SEARCH else ["query"]
    src = FirecrawlSource(
        credentials=_creds(),
        config={
            "operation": op,
            "seed_mode": "list",
            "seed_items": items,
            **(
                {"extraction_schema": json.dumps(_extract_schema())}
                if op == OPERATION_EXTRACT
                else {}
            ),
            **({"self_hosted_native_extraction_enabled": True} if op == OPERATION_EXTRACT else {}),
        },
    )
    assert src._output_table_name == expected


def test_predict_table_names_honors_operation() -> None:
    assert FirecrawlSource.predict_table_names({"operation": "search"}) == [
        "firecrawl_search_results"
    ]
    assert FirecrawlSource.predict_table_names({"operation": "map"}) == ["firecrawl_site_maps"]
    assert FirecrawlSource.predict_table_names({"operation": "crawl"}) == [
        "firecrawl_crawl_results"
    ]
    assert FirecrawlSource.predict_table_names({"operation": "extract"}) == [
        "firecrawl_extractions"
    ]
    assert FirecrawlSource.predict_table_names(
        {"operation": "scrape", "output_table_name": "custom"}
    ) == ["custom"]
