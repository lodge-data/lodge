"""SysML v2 connector: config, paged API reads through the egress guard, file mode, re-sync."""

from __future__ import annotations

import asyncio
import json
from contextlib import nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from lodge_egress import EgressError
from sqlmodel import Session, select

from backend.core.connectors.sources import SourceRegistry
from backend.core.connectors.sources.errors import ConnectorErrorKind
from backend.core.connectors.sources.sysml_v2 import api as sysml_api
from backend.core.connectors.sources.sysml_v2.api import (
    SysmlApiClient,
    SysmlApiError,
    SysmlDataError,
    next_link,
)
from backend.core.connectors.sources.sysml_v2.config import SysmlConfigError
from backend.core.connectors.sources.sysml_v2.source import SysmlV2Source
from backend.core.files import create_file_asset
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable

pytestmark = pytest.mark.unit

FIXTURE = Path(__file__).resolve().parents[2] / "fixtures" / "sysml_v2" / "vehicle_model.json"
BASE = "https://sysml.example.org/api"
PROJECT = "11111111-2222-4333-8444-555555555555"
COMMIT = "99999999-8888-4777-8666-555555555555"
BRANCH = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
PROJECT_URL = f"{BASE}/projects/{PROJECT}"
ELEMENTS_URL = f"{PROJECT_URL}/commits/{COMMIT}/elements"


@dataclass
class _Result:
    status: int = 200
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b"[]"
    truncated: bool = False


class _FakeServer:
    """Stands in for the egress guard's ``fetch``; records every call."""

    def __init__(self, answers: dict[str, Any]) -> None:
        self.answers = answers
        self.calls: list[dict[str, Any]] = []

    def __call__(self, url: str, **kwargs: Any) -> _Result:
        self.calls.append({"url": url, **kwargs})
        answer = self.answers[url]
        if isinstance(answer, list):  # a scripted sequence of answers
            answer = answer.pop(0)
        if isinstance(answer, _Result):
            return answer
        payload, headers = answer if isinstance(answer, tuple) else (answer, {})
        return _Result(headers=headers, body=json.dumps(payload).encode())


def _elements() -> list[Any]:
    return json.loads(FIXTURE.read_text())


def _paged_server(page_size: int = 10) -> _FakeServer:
    items = _elements()
    pages = [items[i : i + page_size] for i in range(0, len(items), page_size)]
    first = f"{ELEMENTS_URL}?page%5Bsize%5D={page_size}"
    answers: dict[str, Any] = {
        PROJECT_URL: {"@id": PROJECT, "defaultBranch": {"@id": BRANCH}},
        f"{PROJECT_URL}/branches/{BRANCH}": {"@id": BRANCH, "head": {"@id": COMMIT}},
    }
    url = first
    for index, page in enumerate(pages):
        following = None
        if index + 1 < len(pages):
            following = f"{ELEMENTS_URL}?page%5Bafter%5D=cursor{index}&page%5Bsize%5D={page_size}"
        headers = {"Link": f'<{following}>; rel="next"'} if following else {}
        answers[url] = (page, headers)
        if following:
            url = following
    return _FakeServer(answers)


def _install(monkeypatch: pytest.MonkeyPatch, server: _FakeServer) -> None:
    monkeypatch.setattr(sysml_api, "_egress_fetch", server)

    async def no_sleep(seconds: float) -> None:
        return None

    monkeypatch.setattr(sysml_api, "_sleep", no_sleep)


def _source(**config: Any) -> SysmlV2Source:
    base = {"base_url": BASE, "project_id": PROJECT, "page_size": 10}
    base.update(config)
    return SysmlV2Source(credentials={"bearer_token": "tok-123"}, config=base)


def _drain(source: SysmlV2Source, stream_name: str) -> list[dict[str, Any]]:
    stream = next(s for s in source.streams() if s.name == stream_name)

    async def run() -> list[dict[str, Any]]:
        return [r.data async for r in stream.read_records("full_refresh", None)]

    return asyncio.run(run())


# ---- registration and config -------------------------------------------------


def test_registers_as_a_three_table_row_per_entity_source() -> None:
    assert SourceRegistry.get("sysml_v2") is SysmlV2Source
    assert SysmlV2Source.OUTPUT_KINDS == ("tables",)
    spec = SysmlV2Source.spec()
    assert set(spec.config_schema["properties"]) == {
        "base_url",
        "project_id",
        "commit_id",
        "branch_id",
        "file_asset_id",
        "page_size",
    }
    assert spec.credentials_schema["properties"]["bearer_token"]["x-lodge-secret"] is True
    assert SysmlV2Source.predict_table_names({}) == ["elements", "relationships", "parse_issues"]
    assert [s.emit_documents for s in _source().streams()] == [False, False, False]
    assert "tok-123" not in repr(_source())


@pytest.mark.parametrize(
    ("config", "message"),
    [
        ({}, "choose a source"),
        ({"base_url": BASE}, "project_id is required"),
        ({"base_url": "ftp://x.example/api", "project_id": "p"}, "http\\(s\\) URL"),
        ({"base_url": "https://user:pw@x.example/api", "project_id": "p"}, "credentials"),
        ({"base_url": f"{BASE}?a=1", "project_id": "p"}, "query string"),
        ({"base_url": BASE, "project_id": "a/b"}, "project_id must be an identifier"),
        ({"base_url": BASE, "project_id": "p", "commit_id": "c", "branch_id": "b"}, "not both"),
        ({"base_url": BASE, "project_id": "p", "page_size": 0}, "page_size"),
        ({"base_url": BASE, "project_id": "p", "page_size": "5"}, "page_size"),
        (
            {"base_url": BASE, "project_id": "p", "file_asset_id": PROJECT},
            "mutually exclusive",
        ),
        ({"file_asset_id": "nope"}, "file_asset_id must be"),
        ({"file_asset_id": PROJECT, "project_id": "p"}, "only apply with base_url"),
    ],
)
def test_config_is_validated_with_clear_errors(config: dict[str, Any], message: str) -> None:
    with pytest.raises(SysmlConfigError, match=message):
        SysmlV2Source(credentials={}, config=config)


def test_file_mode_config_needs_no_credentials_and_drops_any_token() -> None:
    source = SysmlV2Source(credentials={"bearer_token": "x"}, config={"file_asset_id": PROJECT})
    assert source._cfg.is_file and source._cfg.bearer_token is None


# ---- API reads through the guard ----------------------------------------------


def test_default_commit_is_the_default_branch_head_and_every_page_is_followed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = _paged_server(page_size=10)
    _install(monkeypatch, server)
    source = _source()
    elements = _drain(source, "elements")

    assert len(elements) == 27
    urls = [call["url"] for call in server.calls]
    assert urls[:2] == [PROJECT_URL, f"{PROJECT_URL}/branches/{BRANCH}"]
    assert urls[2] == f"{ELEMENTS_URL}?page%5Bsize%5D=10"
    assert urls[3:] == [
        f"{ELEMENTS_URL}?page%5Bafter%5D=cursor0&page%5Bsize%5D=10",
        f"{ELEMENTS_URL}?page%5Bafter%5D=cursor1&page%5Bsize%5D=10",
    ]
    assert {row["commit_id"] for row in elements} == {COMMIT}
    assert {row["source_locator"] for row in elements} == {f"{PROJECT_URL}/commits/{COMMIT}"}
    # The relationship and issue streams reuse the one fetch.
    assert len(_drain(source, "relationships")) == len(source._model.relationships) > 0
    assert _drain(source, "parse_issues") == []
    assert len(server.calls) == 5


def test_explicit_commit_and_branch_skip_the_lookups(monkeypatch: pytest.MonkeyPatch) -> None:
    server = _paged_server(page_size=100)
    _install(monkeypatch, server)
    source = _source(commit_id=COMMIT, page_size=100)
    _drain(source, "elements")
    assert [c["url"] for c in server.calls] == [f"{ELEMENTS_URL}?page%5Bsize%5D=100"]

    server2 = _paged_server(page_size=100)
    _install(monkeypatch, server2)
    _drain(_source(branch_id=BRANCH, page_size=100), "elements")
    assert [c["url"] for c in server2.calls][:2] == [
        f"{PROJECT_URL}/branches/{BRANCH}",
        f"{ELEMENTS_URL}?page%5Bsize%5D=100",
    ]


def test_every_request_goes_through_the_egress_guard_with_the_bearer_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = _paged_server(page_size=100)
    _install(monkeypatch, server)
    _drain(_source(page_size=100), "elements")
    assert server.calls
    for call in server.calls:
        assert getattr(call["authorizer"], "__name__", "") == "authorize"
        assert call["headers"]["Authorization"] == "Bearer tok-123"
        assert call["headers"]["Accept"] == "application/json"
        assert call["max_bytes"] == sysml_api.MAX_PAGE_BYTES


def test_without_a_token_no_authorization_header_is_sent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = _paged_server(page_size=100)
    _install(monkeypatch, server)
    source = SysmlV2Source(
        credentials={}, config={"base_url": BASE, "project_id": PROJECT, "page_size": 100}
    )
    _drain(source, "elements")
    assert all("Authorization" not in call["headers"] for call in server.calls)


def test_the_real_guard_refuses_private_hosts_before_any_request() -> None:
    source = SysmlV2Source(
        credentials={"bearer_token": "secret"},
        config={"base_url": "http://127.0.0.1:9000/api", "project_id": PROJECT},
    )
    with pytest.raises(EgressError, match="not authorized"):
        _drain(source, "elements")
    ok, reason = source.check_connection()
    assert ok is False and "not authorized" in (reason or "")
    assert "secret" not in (reason or "")
    metadata = SysmlV2Source(
        credentials={}, config={"base_url": "http://169.254.169.254/latest", "project_id": "p"}
    )
    with pytest.raises(EgressError):
        _drain(metadata, "elements")


def test_a_next_link_to_another_host_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    server = _paged_server(page_size=10)
    first = f"{ELEMENTS_URL}?page%5Bsize%5D=10"
    page, _ = server.answers[first]
    server.answers[first] = (page, {"Link": '<https://evil.example/steal>; rel="next"'})
    _install(monkeypatch, server)
    with pytest.raises(SysmlDataError, match="different host"):
        _drain(_source(), "elements")
    assert all(call["url"].startswith(BASE) for call in server.calls)


def test_paging_that_never_ends_is_an_error_not_a_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    first = f"{ELEMENTS_URL}?page%5Bsize%5D=10"
    server = _FakeServer(
        {first: ([{"@id": "a", "@type": "Package"}], {"Link": f'<{first}>; rel="next"'})}
    )
    _install(monkeypatch, server)
    client = SysmlApiClient(BASE, None, page_size=10)
    with pytest.raises(SysmlDataError, match="did not terminate"):
        asyncio.run(client.fetch_elements(PROJECT, COMMIT))


def test_link_header_parsing() -> None:
    current = f"{ELEMENTS_URL}?page%5Bsize%5D=2"
    assert next_link({}, current) is None
    assert next_link({"Link": '<x>; rel="prev"'}, current) is None
    both = '<https://h/prev>; rel="prev", <https://h/next?page%5Bafter%5D=z>; rel="next"'
    assert next_link({"link": both}, current) == "https://h/next?page%5Bafter%5D=z"
    assert next_link({"Link": "</api/next?x=1>; rel=next"}, "https://h/api/a") == (
        "https://h/api/next?x=1"
    )


def test_transient_errors_retry_then_succeed_and_hard_errors_surface(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = _FakeServer(
        {
            PROJECT_URL: [
                _Result(status=503),
                _Result(status=429),
                _Result(body=json.dumps({"@id": PROJECT}).encode()),
            ],
            f"{PROJECT_URL}/commits/x/elements?page%5Bsize%5D=5": [_Result(status=404)],
        }
    )
    _install(monkeypatch, server)
    client = SysmlApiClient(BASE, None, page_size=5)
    payload, _ = asyncio.run(client.get(PROJECT_URL))
    assert payload == {"@id": PROJECT}
    assert len(server.calls) == 3
    with pytest.raises(SysmlApiError) as excinfo:
        asyncio.run(client.fetch_elements(PROJECT, "x"))
    assert excinfo.value.status == 404


def test_persistent_server_errors_give_up_after_three_attempts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = _FakeServer({PROJECT_URL: [_Result(status=502)] * 3})
    _install(monkeypatch, server)
    with pytest.raises(SysmlApiError) as excinfo:
        asyncio.run(SysmlApiClient(BASE, None, page_size=5).get(PROJECT_URL))
    assert excinfo.value.status == 502
    assert len(server.calls) == 3


def test_malformed_server_answers_are_data_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    first = f"{ELEMENTS_URL}?page%5Bsize%5D=5"
    server = _FakeServer(
        {
            first: _Result(body=b'{"not": "an array"}'),
            PROJECT_URL: _Result(body=b"<html>"),
        }
    )
    _install(monkeypatch, server)
    client = SysmlApiClient(BASE, None, page_size=5)
    with pytest.raises(SysmlDataError, match="JSON array"):
        asyncio.run(client.fetch_elements(PROJECT, COMMIT))
    with pytest.raises(SysmlDataError, match="did not answer with JSON"):
        asyncio.run(client.get(PROJECT_URL))
    truncated = _FakeServer({PROJECT_URL: _Result(truncated=True)})
    _install(monkeypatch, truncated)
    with pytest.raises(SysmlDataError, match="byte page limit"):
        asyncio.run(client.get(PROJECT_URL))


def test_a_project_without_a_head_commit_asks_for_a_commit_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = _FakeServer({PROJECT_URL: {"@id": PROJECT}})
    _install(monkeypatch, server)
    with pytest.raises(SysmlDataError, match="no default branch"):
        asyncio.run(SysmlApiClient(BASE, None, page_size=5).resolve_commit(PROJECT, None, None))
    server = _FakeServer({f"{PROJECT_URL}/branches/{BRANCH}": {"@id": BRANCH}})
    _install(monkeypatch, server)
    with pytest.raises(SysmlDataError, match="no head commit"):
        asyncio.run(SysmlApiClient(BASE, None, page_size=5).resolve_commit(PROJECT, None, BRANCH))


def test_cancellation_stops_paging_and_commits_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    server = _paged_server(page_size=10)
    _install(monkeypatch, server)
    source = _source()
    source.set_cancel_checker(lambda: True)
    assert _drain(source, "elements") == []
    assert _drain(source, "relationships") == []
    assert (
        source.finalize_sync(
            session_factory=lambda: None,  # type: ignore[arg-type,return-value]
            connector=None,  # type: ignore[arg-type]
            processed_document_ids=[],
        )
        == {}
    )


def test_check_connection_uses_the_guard_and_reports_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = _FakeServer({PROJECT_URL: {"@id": PROJECT}})
    _install(monkeypatch, server)
    assert _source().check_connection() == (True, None)
    assert getattr(server.calls[0]["authorizer"], "__name__", "") == "authorize"
    _install(monkeypatch, _FakeServer({PROJECT_URL: _Result(status=401)}))
    ok, reason = _source().check_connection()
    assert ok is False and "401" in (reason or "")
    assert SysmlV2Source(credentials={}, config={"file_asset_id": PROJECT}).check_connection() == (
        True,
        None,
    )


def test_errors_are_classified_for_the_worker() -> None:
    cat = SysmlV2Source.categorize_error
    assert cat(SysmlApiError(401, "u")).kind == ConnectorErrorKind.AUTH_REVOKED.value
    assert cat(SysmlApiError(403, "u")).kind == ConnectorErrorKind.PERMISSION_DRIFT.value
    assert cat(SysmlApiError(404, "u")).kind == ConnectorErrorKind.CONFIG_INVALID.value
    assert cat(SysmlApiError(429, "u")).kind == ConnectorErrorKind.RATE_LIMITED.value
    assert cat(SysmlApiError(503, "u")).kind == ConnectorErrorKind.UPSTREAM_5XX.value
    assert cat(SysmlApiError(418, "u")).is_terminal is False
    assert cat(SysmlConfigError("x")).is_terminal is True
    assert cat(EgressError("private")).kind == ConnectorErrorKind.CONFIG_INVALID.value
    assert cat(SysmlDataError("x")).kind == ConnectorErrorKind.SCHEMA_MISMATCH.value
    assert cat(RuntimeError("boom")).kind == ConnectorErrorKind.UNKNOWN.value


# ---- idempotent re-sync -------------------------------------------------------


def test_same_commit_yields_identical_row_keys_and_a_new_commit_yields_new_ones(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install(monkeypatch, _paged_server(page_size=100))
    first = _drain(_source(page_size=100), "elements")
    _install(monkeypatch, _paged_server(page_size=100))
    second = _drain(_source(page_size=100), "elements")
    assert [r["row_key"] for r in first] == [r["row_key"] for r in second]
    assert len({r["row_key"] for r in first}) == len(first)

    other = "ffffffff-0000-4000-8000-000000000000"
    server = _paged_server(page_size=100)
    server.answers[f"{PROJECT_URL}/branches/{BRANCH}"] = {"head": {"@id": other}}
    server.answers[f"{PROJECT_URL}/commits/{other}/elements?page%5Bsize%5D=100"] = server.answers[
        f"{ELEMENTS_URL}?page%5Bsize%5D=100"
    ]
    _install(monkeypatch, server)
    moved = _drain(_source(page_size=100), "elements")
    assert not {r["row_key"] for r in moved} & {r["row_key"] for r in first}
    assert {r["element_id"] for r in moved} == {r["element_id"] for r in first}


def test_finalize_upserts_each_table_on_row_key_and_reports_parse_counts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    items = _elements() + ["junk"]
    first = f"{ELEMENTS_URL}?page%5Bsize%5D=100"
    server = _FakeServer({first: (items, {})})
    _install(monkeypatch, server)
    source = _source(commit_id=COMMIT, page_size=100)
    _drain(source, "elements")
    committed: list[dict[str, Any]] = []

    def fake_commit(**kwargs: Any) -> dict[str, Any]:
        committed.append(kwargs)
        return {"id": kwargs["display_name"], "rows": len(kwargs["rows"]), "mode": "upsert"}

    monkeypatch.setattr(
        "backend.core.connectors.sources.sysml_v2.source.commit_tabular_table", fake_commit
    )

    class _Connector:
        id = "connector-1"

    result = source.finalize_sync(
        session_factory=lambda: None,  # type: ignore[arg-type,return-value]
        connector=_Connector(),  # type: ignore[arg-type]
        processed_document_ids=[],
    )
    assert [c["display_name"] for c in committed] == ["elements", "relationships", "parse_issues"]
    assert all(c["key_columns"] == ["row_key"] for c in committed)
    assert [c["source_path"] for c in committed] == [
        "sysml_v2:elements",
        "sysml_v2:relationships",
        "sysml_v2:parse_issues",
    ]
    report = result["sysml_v2"]["report"]
    assert report["items_received"] == 28
    assert report["elements"] == 27
    assert report["issues_error"] == 1
    assert report["source_locator"] == f"{PROJECT_URL}/commits/{COMMIT}"
    assert [t["rows"] for t in result["sysml_v2"]["tables"]] == [27, report["relationships"], 1]


# ---- DB-backed: uploaded file mode and a real re-sync --------------------------


def _connector(db_session: Session, project: Project, **config: Any) -> ConnectorConfig:
    connector = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="sysml_v2",
        display_name="SysML model",
        credentials_encrypted="{}",
        status="active",
        config_json=config,
    )
    db_session.add(connector)
    db_session.commit()
    db_session.refresh(connector)
    return connector


def _upload(db_session: Session, project: Project, data: bytes, filename: str = "vehicle.json"):
    asset = create_file_asset(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        created_by=None,
        data=data,
        filename=filename,
        content_type="application/json",
    )
    db_session.commit()
    return asset


def _bound_file_source(session_factory, connector, asset_id) -> SysmlV2Source:
    source = SysmlV2Source(credentials={}, config={"file_asset_id": str(asset_id)})
    source.bind_runtime(session_factory=session_factory, connector=connector)
    return source


def test_uploaded_file_is_ingested_with_file_provenance_and_resyncs_idempotently(
    db_session: Session,
    project: Project,
    session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Metering and storage quotas read the app database, which this test does
    # not provision; the table write itself is what is under test.
    monkeypatch.setattr(
        "backend.modules.object_storage.metering.resource_operation",
        lambda **kwargs: nullcontext(),
    )
    monkeypatch.setattr(
        "backend.modules.object_storage.capacity.storage_capacity", lambda **kwargs: nullcontext()
    )
    asset = _upload(db_session, project, FIXTURE.read_bytes(), "vehicle.json")
    connector = _connector(db_session, project, file_asset_id=str(asset.id))

    def sync() -> tuple[dict[str, Any], SysmlV2Source]:
        source = _bound_file_source(session_factory, connector, asset.id)
        elements = _drain(source, "elements")
        assert len(elements) == 27
        _drain(source, "relationships")
        _drain(source, "parse_issues")
        result = source.finalize_sync(
            session_factory=session_factory, connector=connector, processed_document_ids=[]
        )
        return result["sysml_v2"], source

    first, source = sync()
    elements = _drain(_bound_file_source(session_factory, connector, asset.id), "elements")
    assert {r["source_locator"] for r in elements} == {"file:vehicle.json"}
    assert {r["source_kind"] for r in elements} == {"file"}
    assert {r["commit_id"] for r in elements}.pop().startswith("sha256-")
    assert [t["display_name"] for t in first["tables"]] == ["elements", "relationships"]
    assert first["tables"][0]["mode"] == "snapshot"

    second, _ = sync()
    assert second["tables"][0]["mode"] == "upsert"

    tables = {
        t.display_name: t
        for t in db_session.exec(
            select(DataTable).where(DataTable.connector_config_id == connector.id)
        ).all()
    }
    db_session.expire_all()
    assert set(tables) == {"elements", "relationships"}
    assert tables["elements"].row_count == 27
    assert tables["relationships"].row_count == first["report"]["relationships"]
    assert tables["elements"].pk_columns == ["row_key"]


def test_file_in_another_project_or_not_json_is_refused_clearly(
    db_session: Session, project: Project, session_factory
) -> None:
    connector = _connector(db_session, project)
    missing = _bound_file_source(session_factory, connector, PROJECT)
    with pytest.raises(SysmlConfigError, match="does not name a file in this project"):
        _drain(missing, "elements")

    bad = _upload(db_session, project, b"<model/>", "model.xml")
    with pytest.raises(SysmlDataError, match="not valid JSON"):
        _drain(_bound_file_source(session_factory, connector, bad.id), "elements")

    unbound = SysmlV2Source(credentials={}, config={"file_asset_id": PROJECT})
    with pytest.raises(SysmlConfigError, match="inside a project sync"):
        _drain(unbound, "elements")


def test_file_with_malformed_items_keeps_the_good_ones_and_reports_the_rest(
    db_session: Session, project: Project, session_factory
) -> None:
    payload = [{"@id": "a", "@type": "Package", "declaredName": "P"}, "bad", {"@type": "X"}]
    asset = _upload(db_session, project, json.dumps(payload).encode())
    connector = _connector(db_session, project)
    source = _bound_file_source(session_factory, connector, asset.id)
    assert [r["element_id"] for r in _drain(source, "elements")] == ["a"]
    issues = _drain(source, "parse_issues")
    assert [i["item_index"] for i in issues] == [1, 2]
    assert source._report["source_locator"] == "file:vehicle.json"


def test_a_token_is_never_sent_to_another_host_on_redirect(monkeypatch) -> None:
    from backend.core.connectors.sources.sysml_v2 import api as api_module

    monkeypatch.setattr(api_module, "is_public_http_url", lambda url: True)
    with_token = api_module.SysmlApiClient("https://models.example.com/api", "secret", page_size=10)
    assert with_token.authorize("https://models.example.com/api/projects/p") is True
    assert with_token.authorize("https://elsewhere.example.net/collect") is False
    without_token = api_module.SysmlApiClient("https://models.example.com/api", None, page_size=10)
    assert without_token.authorize("https://elsewhere.example.net/mirror") is True
