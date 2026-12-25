"""Unit tests for the Firecrawl connector source."""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

from backend.tests.unit.pipelines.firecrawl_connector_helpers import *  # noqa: F403


def test_resolve_items_for_datatable_requires_runtime_binding() -> None:
    src = FirecrawlSource(
        credentials=_creds(),
        config={
            "operation": "scrape",
            "seed_mode": "datatable",
            "seed_datatable_id": str(uuid.uuid4()),
            "seed_column": "url",
        },
    )
    with pytest.raises(FirecrawlConfigError, match="session factory"):
        src._resolve_items()


def test_resolve_items_refuses_cross_project_datatable() -> None:
    """An operator who hand-edits config_json must not be able to point
    a Firecrawl connector at a DataTable belonging to another project."""
    connector_project = uuid.uuid4()
    other_project = uuid.uuid4()
    seed_id = uuid.uuid4()
    src = FirecrawlSource(
        credentials=_creds(),
        config={
            "operation": "scrape",
            "seed_mode": "datatable",
            "seed_datatable_id": str(seed_id),
            "seed_column": "url",
        },
    )

    fake_dt = SimpleNamespace(id=seed_id, project_id=other_project)

    class FakeSession:
        def __enter__(self):
            return self

        def __exit__(self, *_: Any) -> None:
            return None

        def get(self, _model: Any, _id: Any) -> Any:
            return fake_dt

    src.bind_runtime(
        session_factory=lambda: FakeSession(),
        connector=SimpleNamespace(project_id=connector_project),
    )
    with pytest.raises(FirecrawlConfigError, match="different project"):
        src._resolve_items()


def test_search_query_template_renders_from_datatable_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    connector_project = uuid.uuid4()
    seed_id = uuid.uuid4()
    src = FirecrawlSource(
        credentials=_creds(),
        config={
            "operation": "search",
            "seed_mode": "datatable",
            "seed_datatable_id": str(seed_id),
            "query_template": "{full_name} {company} {city} LinkedIn",
        },
    )

    fake_dt = SimpleNamespace(id=seed_id, project_id=connector_project)

    class FakeSession:
        def __enter__(self):
            return self

        def __exit__(self, *_: Any) -> None:
            return None

        def get(self, _model: Any, _id: Any) -> Any:
            return fake_dt

    monkeypatch.setattr(
        "backend.core.tables.storage.tiered_read.read_rows",
        lambda *_args, **_kwargs: SimpleNamespace(
            columns=["full_name", "company", "city"],
            rows=[
                {"full_name": "Ada Lovelace", "company": "Analytical Engines", "city": "London"},
                {"full_name": "Grace Hopper", "company": "Navy", "city": ""},
                {"full_name": "Ada Lovelace", "company": "Analytical Engines", "city": "London"},
            ],
        ),
    )
    src.bind_runtime(
        session_factory=lambda: FakeSession(),
        connector=SimpleNamespace(project_id=connector_project),
    )

    assert src._resolve_items() == [
        "Ada Lovelace Analytical Engines London LinkedIn",
        "Grace Hopper Navy LinkedIn",
    ]


def test_search_query_template_ignores_stale_seed_column(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector_project = uuid.uuid4()
    seed_id = uuid.uuid4()
    src = FirecrawlSource(
        credentials=_creds(),
        config={
            "operation": "search",
            "seed_mode": "datatable",
            "seed_datatable_id": str(seed_id),
            "seed_column": "title",
            "query_template": "{full_name} {company} LinkedIn",
        },
    )

    fake_dt = SimpleNamespace(id=seed_id, project_id=connector_project)

    class FakeSession:
        def __enter__(self):
            return self

        def __exit__(self, *_: Any) -> None:
            return None

        def get(self, _model: Any, _id: Any) -> Any:
            return fake_dt

    monkeypatch.setattr(
        "backend.core.tables.storage.tiered_read.read_rows",
        lambda *_args, **_kwargs: SimpleNamespace(
            columns=["full_name", "company"],
            rows=[{"full_name": "Ada Lovelace", "company": "Analytical Engines"}],
        ),
    )
    src.bind_runtime(
        session_factory=lambda: FakeSession(),
        connector=SimpleNamespace(project_id=connector_project),
    )

    assert src._resolve_items() == ["Ada Lovelace Analytical Engines LinkedIn"]


def test_search_query_template_rejects_unknown_datatable_column(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector_project = uuid.uuid4()
    seed_id = uuid.uuid4()
    src = FirecrawlSource(
        credentials=_creds(),
        config={
            "operation": "search",
            "seed_mode": "datatable",
            "seed_datatable_id": str(seed_id),
            "query_template": "{full_name} {missing}",
        },
    )

    fake_dt = SimpleNamespace(id=seed_id, project_id=connector_project)

    class FakeSession:
        def __enter__(self):
            return self

        def __exit__(self, *_: Any) -> None:
            return None

        def get(self, _model: Any, _id: Any) -> Any:
            return fake_dt

    monkeypatch.setattr(
        "backend.core.tables.storage.tiered_read.read_rows",
        lambda *_args, **_kwargs: SimpleNamespace(
            columns=["full_name"],
            rows=[{"full_name": "Ada Lovelace"}],
        ),
    )
    src.bind_runtime(
        session_factory=lambda: FakeSession(),
        connector=SimpleNamespace(project_id=connector_project),
    )

    with pytest.raises(FirecrawlConfigError, match="unknown column"):
        src._resolve_items()


def test_spec_marks_api_key_secret_and_operation_enum() -> None:
    spec = FirecrawlSource.spec()
    assert spec.credentials_schema["properties"]["api_key"]["x-lodge-secret"] is True
    op = spec.config_schema["properties"]["operation"]
    assert op["enum"] == ["scrape", "extract", "search", "map", "crawl"]
    assert op["default"] == "scrape"
    assert spec.config_schema["required"] == ["operation", "seed_mode"]
    template = spec.config_schema["properties"]["query_template"]
    assert template["format"] == "textarea"
    extraction = spec.config_schema["properties"]["extraction_schema"]
    assert extraction["format"] == "textarea"
