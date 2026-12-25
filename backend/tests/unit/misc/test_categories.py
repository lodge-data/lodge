"""Unit tests for backend.core.ingestion.categories.

No I/O, no database. Pure classification and config validation logic.
"""

from __future__ import annotations

import pytest

from backend.core.ingestion.categories import (
    ALL_CATEGORIES,
    ALLOWED_MODES,
    DEFAULT_INGEST_CONFIG,
    classify,
    effective_ingest_config_for_folder,
    is_valid_category,
    is_valid_mode,
    merge_with_defaults,
    resolve_ingest_mode,
    validate_ingest_config,
    validate_ingest_overrides_config,
)

pytestmark = pytest.mark.unit


class TestClassify:
    def test_pdf_by_mime(self):
        assert classify("application/pdf", "report.pdf") == "documents"

    def test_docx_by_mime(self):
        assert (
            classify(
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "contract.docx",
            )
            == "documents"
        )

    def test_google_doc_by_mime(self):
        assert classify("application/vnd.google-apps.document", "My Doc") == "documents"

    def test_google_slides_by_mime(self):
        assert classify("application/vnd.google-apps.presentation", "Deck") == "documents"

    def test_google_sheet_by_mime(self):
        assert classify("application/vnd.google-apps.spreadsheet", "Budget") == "spreadsheets"

    def test_csv_by_mime(self):
        assert classify("text/csv", "data.csv") == "spreadsheets"

    def test_csv_with_charset_suffix(self):
        # Real Drive/Google responses include "; charset=utf-8" on text types.
        assert classify("text/csv; charset=utf-8", "data.csv") == "spreadsheets"

    def test_xlsx_by_mime(self):
        assert (
            classify(
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "sheet.xlsx",
            )
            == "spreadsheets"
        )

    def test_png_by_mime(self):
        assert classify("image/png", "photo.png") == "images"

    def test_mp4_by_mime(self):
        assert classify("video/mp4", "clip.mp4") == "video"

    def test_mp3_by_mime(self):
        assert classify("audio/mpeg", "song.mp3") == "audio"

    def test_octet_stream_falls_back_to_pdf_extension(self):
        assert classify("application/octet-stream", "report.pdf") == "documents"

    def test_octet_stream_falls_back_to_pptx_extension(self):
        # Per the categorization fix — PowerPoint extension must map to documents
        # even when Drive returns octet-stream.
        assert classify("application/octet-stream", "deck.pptx") == "documents"

    def test_unknown_mime_and_extension_lands_in_other(self):
        assert classify("application/x-zip", "archive.zip") == "other"

    def test_none_mime_with_extension(self):
        assert classify(None, "report.pdf") == "documents"

    def test_none_mime_no_extension_lands_in_other(self):
        assert classify(None, "README") == "other"

    def test_empty_mime_and_filename(self):
        assert classify(None, None) == "other"


class TestValidateIngestConfig:
    def test_valid(self):
        validate_ingest_config({"documents": "extract"})  # no raise

    def test_all_categories_valid(self):
        validate_ingest_config(
            {
                "documents": "extract",
                "spreadsheets": "tables",
                "images": "register",
                "audio": "register",
                "video": "register",
                "other": "register",
            }
        )

    def test_unknown_category_raises(self):
        with pytest.raises(ValueError, match="unknown categories"):
            validate_ingest_config({"garbage": "extract"})

    def test_invalid_mode_raises(self):
        with pytest.raises(ValueError, match="invalid mode"):
            validate_ingest_config({"documents": "tables"})

    def test_cross_category_mode_raises(self):
        # "extract" is only valid for documents — using it for spreadsheets
        # must fail even though "extract" is a known mode elsewhere.
        with pytest.raises(ValueError, match="invalid mode"):
            validate_ingest_config({"spreadsheets": "extract"})

    def test_nested_value_raises(self):
        with pytest.raises(ValueError, match="invalid mode"):
            validate_ingest_config({"documents": {"nested": "extract"}})

    def test_bool_value_raises(self):
        with pytest.raises(ValueError, match="invalid mode"):
            validate_ingest_config({"documents": True})

    def test_int_value_raises(self):
        with pytest.raises(ValueError, match="invalid mode"):
            validate_ingest_config({"documents": 1})

    def test_non_dict_raises(self):
        with pytest.raises(ValueError, match="must be an object"):
            validate_ingest_config(["documents"])  # type: ignore[arg-type]


class TestMergeWithDefaults:
    def test_none_returns_defaults(self):
        result = merge_with_defaults(None)
        assert result == DEFAULT_INGEST_CONFIG

    def test_empty_returns_defaults(self):
        assert merge_with_defaults({}) == DEFAULT_INGEST_CONFIG

    def test_every_category_is_on_by_default(self):
        assert merge_with_defaults(None) == {
            "documents": "extract",
            "spreadsheets": "tables",
            "images": "register",
            "audio": "register",
            "video": "register",
            "other": "register",
        }

    def test_partial_override(self):
        result = merge_with_defaults({"spreadsheets": "off"})
        assert result["spreadsheets"] == "off"
        assert result["documents"] == "extract"  # default preserved

    def test_invalid_values_silently_dropped(self):
        # merge is defensive — PATCH validation is the strict gate.
        result = merge_with_defaults({"documents": "garbage", "spreadsheets": "tables"})
        assert result["documents"] == "extract"  # fell back to default
        assert result["spreadsheets"] == "tables"  # valid override kept

    def test_unknown_keys_dropped(self):
        result = merge_with_defaults({"garbage_category": "off", "documents": "off"})
        assert "garbage_category" not in result
        assert result["documents"] == "off"


class TestIngestOverrides:
    def test_validates_folder_and_source_overrides(self):
        validate_ingest_overrides_config(
            {
                "folders": {"Studies/Interviews": {"documents": "off"}},
                "sources": {"provider-file-id": {"spreadsheets": "tables"}},
            }
        )

    def test_rejects_invalid_override_mode(self):
        with pytest.raises(ValueError, match="invalid mode"):
            validate_ingest_overrides_config({"folders": {"Studies": {"documents": "tables"}}})

    def test_folder_overrides_cascade_to_descendants(self):
        cfg = {
            "ingest": {"documents": "extract", "spreadsheets": "off"},
            "ingest_overrides": {
                "folders": {
                    "Studies": {"documents": "off"},
                    "Studies/Sheets": {"spreadsheets": "tables"},
                }
            },
        }

        effective = effective_ingest_config_for_folder(cfg, "Studies/Sheets/2026")

        assert effective["documents"] == "off"
        assert effective["spreadsheets"] == "tables"

    def test_source_override_wins_over_folder_override(self):
        class File:
            path = "provider-file-id"
            folder_path = "Studies"

        cfg = {
            "ingest": {"documents": "extract"},
            "ingest_overrides": {
                "folders": {"Studies": {"documents": "off"}},
                "sources": {"provider-file-id": {"documents": "extract"}},
            },
        }

        mode, route = resolve_ingest_mode(cfg, File(), "documents")

        assert mode == "extract"
        assert route == {"scope": "source", "path": "provider-file-id"}


class TestHelpers:
    @pytest.mark.parametrize("cat", ALL_CATEGORIES)
    def test_every_category_is_valid(self, cat):
        assert is_valid_category(cat)

    def test_unknown_category_invalid(self):
        assert not is_valid_category("garbage")

    def test_is_valid_mode_respects_per_category_allowlist(self):
        assert is_valid_mode("documents", "extract")
        assert not is_valid_mode("documents", "tables")
        assert is_valid_mode("spreadsheets", "tables")
        assert not is_valid_mode("spreadsheets", "register")

    def test_allowed_modes_covers_every_category(self):
        assert set(ALLOWED_MODES.keys()) == set(ALL_CATEGORIES)
