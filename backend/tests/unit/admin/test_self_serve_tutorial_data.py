"""Public tutorial downloads stay complete and synchronized with the reference scenario."""

from __future__ import annotations

import csv
import json
import zipfile
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).parents[4]
DOWNLOADS = ROOT / "docs-site/static/downloads"
DATASET = DOWNLOADS / "logistics-control-tutorial"


def test_tutorial_csvs_preserve_all_reference_rows_and_road_geometry() -> None:
    csv.field_size_limit(16 * 1024 * 1024)
    definition = json.loads(
        (ROOT / "backend/data/self_serve_operations_starter/definition.json").read_text()
    )
    expected_counts = {
        table["source_filename"]: len(table["rows"]) for table in definition["tables"]
    }
    for filename, expected_count in expected_counts.items():
        with (DATASET / filename).open(newline="", encoding="utf-8") as source:
            rows = list(csv.DictReader(source))
        assert len(rows) == expected_count

    with (DATASET / "delivery_exceptions.csv").open(newline="", encoding="utf-8") as source:
        exception = next(row for row in csv.DictReader(source) if row["exception_id"] == "EXC-1042")
    recovery = json.loads(exception["recovery_route"])
    assert recovery["provider"] == "OSRM"
    assert recovery["road_backed"] is True
    assert len(recovery["geometry"]["coordinates"]) == 11_826


def test_every_tutorial_exception_names_the_shipment_it_is_about() -> None:
    """The walkthrough asks for this link, so an agent must not have to infer it."""

    csv.field_size_limit(16 * 1024 * 1024)

    def rows(filename: str) -> list[dict[str, str]]:
        with (DATASET / filename).open(newline="", encoding="utf-8") as source:
            return list(csv.DictReader(source))

    parts = {row["shipment_id"]: row["part_number"] for row in rows("shipments.csv")}
    for row in rows("delivery_exceptions.csv"):
        assert parts[row["shipment_id"]] == row["part_number"]


def test_tutorial_archive_contains_only_the_public_upload_package() -> None:
    archive_path = DOWNLOADS / "lodge-logistics-control-tutorial.zip"
    with zipfile.ZipFile(archive_path) as archive:
        assert set(archive.namelist()) == {
            "README.md",
            "delivery_exceptions.csv",
            "facilities.csv",
            "shipments.csv",
            "suppliers.csv",
        }
        assert all(not info.is_dir() and info.file_size > 0 for info in archive.infolist())
