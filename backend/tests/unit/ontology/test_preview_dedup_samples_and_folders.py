"""Preview sample and folder-tree tests for connector preview helpers."""

from __future__ import annotations

import uuid

import pytest

import backend.core.connectors.preview as preview_module
from backend.core.connectors.preview import _file_sample, compute_preview
from backend.models.connectors.configs import ConnectorConfig
from backend.tests.unit.ontology.preview_dedup_helpers import make_file

pytestmark = pytest.mark.unit


class TestPreviewFileSample:
    def test_includes_folder_path_and_provider_ancestry(self):
        file = make_file()
        file.folder_path = "Studies/Interviews"
        file.provider_ancestry = [
            {"id": "folder-1", "name": "Studies"},
            {"id": "folder-2", "name": "Interviews"},
        ]

        assert _file_sample(file, "new") == {
            "name": "report.pdf",
            "size": 1024,
            "state": "new",
            "source_path": "drive-id-abc",
            "folder_path": "Studies/Interviews",
            "provider_ancestry": [
                {"id": "folder-1", "name": "Studies"},
                {"id": "folder-2", "name": "Interviews"},
            ],
        }

    def test_includes_structured_group(self):
        file = make_file(name="Workbook.xlsx")
        file.structured_group = {
            "kind": "workbook",
            "key": "workbook:drive-id-abc",
            "label": "Workbook.xlsx",
            "folder_path": "Studies",
            "file_count": 1,
        }

        assert _file_sample(file, "new")["structured_group"] == {
            "kind": "workbook",
            "key": "workbook:drive-id-abc",
            "label": "Workbook.xlsx",
            "folder_path": "Studies",
            "file_count": 1,
        }


class TestPreviewFolderTree:
    def test_compute_preview_preserves_deep_nested_folder_hierarchy(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ):
        monkeypatch.setattr(preview_module, "build_existing_doc_index", lambda *_: {})
        monkeypatch.setattr(preview_module, "_resolve_pricing_models", lambda *_: (None, None, []))

        document = make_file(path="doc-1", name="interview.pdf", size=100)
        document.folder_path = "Studies/2026/Interviews/Round 1"
        connector = ConnectorConfig(
            project_id=uuid.uuid4(),
            connector_type="google_drive",
            display_name="Drive",
            credentials_encrypted="",
            config_json={"ingest": {"documents": "extract"}},
        )

        result = compute_preview(object(), connector, [document])  # type: ignore[arg-type]

        folders = {folder["path"]: folder for folder in result["folder_tree"]}
        assert [folder["path"] for folder in result["folder_tree"]] == [
            "",
            "Studies",
            "Studies/2026",
            "Studies/2026/Interviews",
            "Studies/2026/Interviews/Round 1",
        ]
        assert folders["Studies/2026/Interviews/Round 1"]["parent_path"] == (
            "Studies/2026/Interviews"
        )
        assert folders["Studies/2026/Interviews/Round 1"]["depth"] == 4
        assert folders["Studies/2026/Interviews/Round 1"]["files_to_process"] == 1

    def test_compute_preview_adds_folder_tree_counts(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(preview_module, "build_existing_doc_index", lambda *_: {})
        monkeypatch.setattr(preview_module, "_resolve_pricing_models", lambda *_: (None, None, []))

        document = make_file(path="doc-1", name="interview.pdf", size=100)
        document.folder_path = "Studies/Interviews"
        spreadsheet = make_file(
            path="sheet-1",
            name="participants.csv",
            size=50,
            mime_type="text/csv",
        )
        spreadsheet.folder_path = "Studies"
        connector = ConnectorConfig(
            project_id=uuid.uuid4(),
            connector_type="google_drive",
            display_name="Drive",
            credentials_encrypted="",
            config_json={
                "ingest": {
                    "documents": "extract",
                    "spreadsheets": "off",
                    "images": "off",
                    "audio": "off",
                    "video": "off",
                    "other": "off",
                }
            },
        )

        result = compute_preview(object(), connector, [document, spreadsheet])  # type: ignore[arg-type]

        folders = {folder["path"]: folder for folder in result["folder_tree"]}
        assert folders[""]["total_files"] == 2
        assert folders[""]["files_to_process"] == 1
        assert folders[""]["files_to_skip"] == 1
        assert folders["Studies"]["total_files"] == 2
        assert folders["Studies"]["by_category"]["documents"] == 1
        assert folders["Studies"]["by_category"]["spreadsheets"] == 1
        assert folders["Studies"]["skipped_off"] == 1
        assert folders["Studies"]["depth"] == 1
        assert folders["Studies/Interviews"]["total_files"] == 1
        assert folders["Studies/Interviews"]["files_to_process"] == 1
        assert folders["Studies/Interviews"]["depth"] == 2
        assert [folder["path"] for folder in result["folder_tree"]] == [
            "",
            "Studies",
            "Studies/Interviews",
        ]

    def test_compute_preview_adds_structured_table_groups(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ):
        monkeypatch.setattr(preview_module, "build_existing_doc_index", lambda *_: {})
        monkeypatch.setattr(preview_module, "_resolve_pricing_models", lambda *_: (None, None, []))

        workbook = make_file(
            path="workbook-1",
            name="Study.xlsx",
            size=50,
            mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        workbook.folder_path = "Studies"
        csv_a = make_file(path="csv-a", name="people.csv", size=10, mime_type="text/csv")
        csv_a.folder_path = "Studies/Data"
        csv_b = make_file(path="csv-b", name="events.csv", size=20, mime_type="text/csv")
        csv_b.folder_path = "Studies/Data"
        connector = ConnectorConfig(
            project_id=uuid.uuid4(),
            connector_type="google_drive",
            display_name="Drive",
            credentials_encrypted="",
            config_json={"ingest": {"spreadsheets": "tables"}},
        )

        result = compute_preview(object(), connector, [workbook, csv_a, csv_b])  # type: ignore[arg-type]

        assert result["structured_table_groups"] == [
            {
                "kind": "csv_bundle",
                "key": "csv-bundle:Studies/Data",
                "label": "Studies/Data CSV bundle",
                "folder_path": "Studies/Data",
                "file_count": 2,
                "total_bytes": 30,
            },
            {
                "kind": "workbook",
                "key": "workbook:workbook-1",
                "label": "Study.xlsx",
                "folder_path": "Studies",
                "file_count": 1,
                "total_bytes": 50,
            },
        ]
        samples = result["by_category"]["spreadsheets"]["files"]
        assert samples[0]["structured_group"]["kind"] == "workbook"
        assert samples[1]["structured_group"]["kind"] == "csv_bundle"

    def test_folder_overrides_change_preview_routes(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(preview_module, "build_existing_doc_index", lambda *_: {})
        monkeypatch.setattr(preview_module, "_resolve_pricing_models", lambda *_: (None, None, []))

        document = make_file(path="doc-1", name="interview.pdf", size=100)
        document.folder_path = "Studies/Interviews"
        spreadsheet = make_file(
            path="sheet-1",
            name="participants.csv",
            size=50,
            mime_type="text/csv",
        )
        spreadsheet.folder_path = "Studies"
        connector = ConnectorConfig(
            project_id=uuid.uuid4(),
            connector_type="google_drive",
            display_name="Drive",
            credentials_encrypted="",
            config_json={
                "ingest": {"documents": "extract", "spreadsheets": "off"},
                "ingest_overrides": {
                    "folders": {
                        "Studies": {"spreadsheets": "tables"},
                        "Studies/Interviews": {"documents": "off"},
                    }
                },
            },
        )

        result = compute_preview(object(), connector, [document, spreadsheet])  # type: ignore[arg-type]

        assert result["by_category"]["documents"]["skipped_off"] == 1
        assert result["by_category"]["spreadsheets"]["new"] == 1
        folders = {folder["path"]: folder for folder in result["folder_tree"]}
        assert folders["Studies"]["effective_ingest"]["spreadsheets"] == "tables"
        assert folders["Studies/Interviews"]["effective_ingest"]["documents"] == "off"
        doc_sample = result["by_category"]["documents"]["files"][0]
        assert doc_sample["effective_mode"] == "off"
        assert doc_sample["override_scope"] == "folder"

    def test_source_override_wins_over_folder_preview_route(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(preview_module, "build_existing_doc_index", lambda *_: {})
        monkeypatch.setattr(preview_module, "_resolve_pricing_models", lambda *_: (None, None, []))

        document = make_file(path="doc-1", name="interview.pdf", size=100)
        document.folder_path = "Studies"
        connector = ConnectorConfig(
            project_id=uuid.uuid4(),
            connector_type="google_drive",
            display_name="Drive",
            credentials_encrypted="",
            config_json={
                "ingest": {"documents": "extract"},
                "ingest_overrides": {
                    "folders": {"Studies": {"documents": "off"}},
                    "sources": {"doc-1": {"documents": "extract"}},
                },
            },
        )

        result = compute_preview(object(), connector, [document])  # type: ignore[arg-type]

        assert result["by_category"]["documents"]["new"] == 1
        sample = result["by_category"]["documents"]["files"][0]
        assert sample["effective_mode"] == "extract"
        assert sample["override_scope"] == "source"
