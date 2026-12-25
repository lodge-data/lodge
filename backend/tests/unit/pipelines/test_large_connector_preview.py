"""A connector preview must not promise transfers that execution cannot perform."""

import uuid
from types import SimpleNamespace

import pytest

import backend.core.connectors.preview as preview_module
from backend.config import settings
from backend.core.connectors.preview import compute_preview
from backend.core.ingestion.handlers import GenericFileAssetHandler
from backend.models.connectors.configs import ConnectorConfig
from backend.tests.unit.ontology.preview_dedup_helpers import make_file


def test_preview_reports_blocked_large_files_and_estimates_transfer_time(monkeypatch):
    monkeypatch.setattr(settings, "max_upload_bytes", 4)
    monkeypatch.setattr(settings, "max_chunked_upload_bytes", 100_000_000)
    monkeypatch.setattr(settings, "malware_scan_required", False)
    monkeypatch.setattr(preview_module, "build_existing_doc_index", lambda *_: {})
    monkeypatch.setattr(preview_module, "_resolve_pricing_models", lambda *_: (None, None, []))
    connector = ConnectorConfig(
        project_id=uuid.uuid4(),
        connector_type="google_drive",
        display_name="Drive",
        credentials_encrypted="",
        config_json={},
    )
    good = make_file(path="good", name="game.mov", size=40_000_000, mime_type="video/quicktime")
    good.content_hash = "a" * 32
    missing = make_file(path="missing", name="other.mov", size=20, mime_type="video/quicktime")
    too_big = make_file(
        path="too-big",
        name="too-big.mov",
        size=settings.connector_staging_limit_bytes + 1,
        mime_type="video/quicktime",
    )
    too_big.content_hash = "b" * 32
    monkeypatch.setattr(settings, "max_chunked_upload_bytes", too_big.size + 1)
    result = compute_preview(object(), connector, [good, missing, too_big])  # type: ignore[arg-type]
    assert result["totals"]["files_to_process"] == 1
    assert result["totals"]["files_to_skip"] == 2
    assert result["totals"]["total_bytes_to_process"] == 40_000_000
    assert result["totals"]["estimated_wallclock_seconds"] > 1
    videos = result["by_category"]["video"]
    assert videos["blocked"] == 2
    assert next(f for f in videos["files"] if f["source_path"] == "missing")["reason"]
    assert (
        "staging limit"
        in next(f for f in videos["files"] if f["source_path"] == "too-big")["reason"]
    )
    assert result["folder_tree"][0]["blocked"] == 2


@pytest.mark.asyncio
async def test_unknown_media_size_is_blocked_before_download(monkeypatch):
    monkeypatch.setattr(preview_module, "build_existing_doc_index", lambda *_: {})
    monkeypatch.setattr(preview_module, "_resolve_pricing_models", lambda *_: (None, None, []))
    connector = ConnectorConfig(
        project_id=uuid.uuid4(),
        connector_type="google_drive",
        display_name="Drive",
        credentials_encrypted="",
        config_json={},
    )
    video = make_file(path="unknown", name="game.mov", size=0, mime_type="video/quicktime")
    preview = compute_preview(object(), connector, [video])  # type: ignore[arg-type]
    assert preview["by_category"]["video"]["files"][0]["state"] == "blocked"
    assert "source size" in preview["by_category"]["video"]["files"][0]["reason"]

    async def reject_download(_path):
        raise AssertionError("unknown-size media must not be buffered")

    result = await GenericFileAssetHandler().handle(
        file_info=video,
        provider=SimpleNamespace(read_file=reject_download),  # type: ignore[arg-type]
        connector=connector,
        pipeline=None,
        session_factory=lambda: None,  # type: ignore[arg-type,return-value]
    )
    assert result.status == "skipped"
    assert "source size" in result.error
