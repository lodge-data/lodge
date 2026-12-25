"""File-state dedup tests for connector preview helpers."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from backend.core.connectors.preview import compute_file_state
from backend.tests.unit.ontology.preview_dedup_helpers import make_file

pytestmark = pytest.mark.unit


class TestComputeFileState:
    def test_new_when_not_in_index(self):
        file = make_file()
        assert compute_file_state(file, {}) == "new"

    def test_unchanged_when_same_mtime(self):
        file = make_file(modified_at=datetime(2026, 4, 1, tzinfo=timezone.utc))
        index = {
            file.path: {
                "status": "complete",
                "updated_at": datetime(2026, 4, 1, tzinfo=timezone.utc),
            }
        }
        assert compute_file_state(file, index) == "unchanged"

    def test_unchanged_when_source_older_than_document(self):
        file = make_file(modified_at=datetime(2026, 3, 1, tzinfo=timezone.utc))
        index = {
            file.path: {
                "status": "complete",
                "updated_at": datetime(2026, 4, 1, tzinfo=timezone.utc),
            }
        }
        assert compute_file_state(file, index) == "unchanged"

    def test_modified_when_source_newer_than_document(self):
        file = make_file(modified_at=datetime(2026, 4, 1, tzinfo=timezone.utc))
        index = {
            file.path: {
                "status": "complete",
                "updated_at": datetime(2026, 4, 1, tzinfo=timezone.utc) - timedelta(days=1),
            }
        }
        assert compute_file_state(file, index) == "modified"

    def test_failed_previously_takes_precedence_over_mtime(self):
        file = make_file(modified_at=datetime(2026, 4, 1, tzinfo=timezone.utc))
        index = {
            file.path: {
                "status": "failed",
                "updated_at": datetime(2026, 4, 1, tzinfo=timezone.utc),
            }
        }
        assert compute_file_state(file, index) == "failed_previously"

    @pytest.mark.parametrize("status", ["pending", "pending_embedding"])
    def test_incomplete_document_is_retried_even_when_source_is_older(self, status: str):
        file = make_file(modified_at=datetime(2026, 3, 1, tzinfo=timezone.utc))
        index = {
            file.path: {
                "status": status,
                "updated_at": datetime(2026, 4, 1, tzinfo=timezone.utc),
            }
        }

        assert compute_file_state(file, index) == "failed_previously"

    def test_skipped_permanent_takes_precedence(self):
        file = make_file(modified_at=datetime(2026, 4, 5, tzinfo=timezone.utc))
        index = {
            file.path: {
                "status": "skipped_permanent",
                "updated_at": datetime(2026, 4, 1, tzinfo=timezone.utc),
            }
        }
        assert compute_file_state(file, index) == "skipped_permanent"

    def test_fallback_lookup_by_display_name(self):
        file = make_file(path="drive-id-abc", name="legacy.pdf")
        index = {
            "legacy.pdf": {
                "status": "complete",
                "updated_at": datetime(2026, 4, 1, tzinfo=timezone.utc),
            }
        }
        assert compute_file_state(file, index) == "unchanged"

    def test_none_updated_at_falls_through_to_unchanged(self):
        file = make_file(modified_at=datetime(2026, 4, 1, tzinfo=timezone.utc))
        index = {
            file.path: {
                "status": "complete",
                "updated_at": None,
            }
        }
        assert compute_file_state(file, index) == "unchanged"

    def test_failed_row_with_none_updated_at_still_retries(self):
        file = make_file(modified_at=datetime(2026, 4, 1, tzinfo=timezone.utc))
        index = {
            file.path: {
                "status": "failed",
                "updated_at": None,
            }
        }
        assert compute_file_state(file, index) == "failed_previously"

    def test_source_id_preferred_over_name_on_collision(self):
        file = make_file(
            path="drive-id-abc",
            name="report.pdf",
            modified_at=datetime(2026, 4, 10, tzinfo=timezone.utc),
        )
        index = {
            "drive-id-abc": {
                "status": "complete",
                "updated_at": datetime(2026, 4, 10, tzinfo=timezone.utc),
            },
            "report.pdf": {
                "status": "failed",
                "updated_at": datetime(2026, 4, 10, tzinfo=timezone.utc),
            },
        }
        assert compute_file_state(file, index) == "unchanged"

    def test_content_hash_and_provider_ancestry_match_when_source_id_changes(self):
        file = make_file(path="new-provider-id", name="report.pdf")
        file.content_hash = "provider-md5"
        file.provider_ancestry = [
            {"id": "folder-1", "name": "Studies"},
            {"id": "folder-2", "name": "Interviews"},
        ]
        index = {
            "by_source_path": {},
            "by_content_path": {
                ("provider-md5", "folder-1/folder-2/report.pdf"): {
                    "status": "complete",
                    "updated_at": datetime(2026, 4, 1, tzinfo=timezone.utc),
                }
            },
        }

        assert compute_file_state(file, index) == "unchanged"

    def test_content_hash_without_matching_ancestry_is_new(self):
        file = make_file(path="new-provider-id", name="report.pdf")
        file.content_hash = "provider-md5"
        file.provider_ancestry = [{"id": "folder-2", "name": "Interviews"}]
        index = {
            "by_source_path": {},
            "by_content_path": {
                ("provider-md5", "folder-1/report.pdf"): {
                    "status": "complete",
                    "updated_at": datetime(2026, 4, 1, tzinfo=timezone.utc),
                }
            },
        }

        assert compute_file_state(file, index) == "new"

    def test_duplicate_filenames_in_different_nested_folders_do_not_collide(self):
        file = make_file(path="new-provider-id", name="transcript.pdf")
        file.content_hash = "same-provider-md5"
        file.provider_ancestry = [
            {"id": "study-a", "name": "Study A"},
            {"id": "round-2", "name": "Round 2"},
        ]
        index = {
            "by_source_path": {},
            "by_content_path": {
                ("same-provider-md5", "study-a/round-1/transcript.pdf"): {
                    "status": "complete",
                    "updated_at": datetime(2026, 4, 1, tzinfo=timezone.utc),
                },
                ("same-provider-md5", "study-a/round-2/transcript.pdf"): {
                    "status": "failed",
                    "updated_at": datetime(2026, 4, 1, tzinfo=timezone.utc),
                },
            },
        }

        assert compute_file_state(file, index) == "failed_previously"


@pytest.mark.parametrize("receipt", ["missing", "failed", "complete", "provider_changed"])
def test_spreadsheet_extraction_receipt_controls_dedup(receipt):
    from backend.core.ingestion.sheet_positions import TABLE_FORMAT_VERSION

    modified = datetime(2026, 4, 1, tzinfo=timezone.utc)
    file = make_file(modified_at=modified)
    metadata = {"source": "connector_spreadsheet", "table_format": TABLE_FORMAT_VERSION}
    if receipt != "missing":
        metadata.update(
            {
                "structured_tables_synced_at": (modified + timedelta(hours=1)).isoformat(),
                "structured_tables_content_hash": "old" if receipt == "failed" else "current",
                "structured_tables_source_modified_at": modified.isoformat(),
            }
        )
    if receipt == "provider_changed":
        file.modified_at = modified + timedelta(minutes=30)
    index = {
        file.path: {
            "asset_kind": "file",
            "status": "complete",
            "content_hash": "current",
            "updated_at": modified + timedelta(days=1),
            "extra_metadata": metadata,
        }
    }
    assert compute_file_state(file, index) == ("unchanged" if receipt == "complete" else "modified")
