#!/usr/bin/env python3
"""Export the public Lodge Free tutorial dataset from its reviewed scenario data."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from tutorial_exports import deterministic_zip, run_export_cli, table_csv  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
DEFINITION_PATH = ROOT / "backend/data/self_serve_operations_starter/definition.json"
OUTPUT_DIRECTORY = ROOT / "docs-site/static/downloads/logistics-control-tutorial"
ARCHIVE_PATH = ROOT / "docs-site/static/downloads/lodge-logistics-control-tutorial.zip"
README_PATH = OUTPUT_DIRECTORY / "README.md"
FIXED_ZIP_TIMESTAMP = (2026, 8, 25, 0, 0, 0)


def _readme() -> str:
    return """# Lodge Logistics Control tutorial data

This package contains the four source tables used in the Lodge Free hands-on tutorial:

- `suppliers.csv` — supplier identity, location, performance, risk, and ownership.
- `facilities.csv` — receiving sites, location, output, and operational ownership.
- `shipments.csv` — inbound shipments, current position, and persisted OSRM road routes.
- `delivery_exceptions.csv` — route alerts, projected delay, exposure, and prepared recovery plans.

The companies, shipments, and alerts are fictional evaluation data. The road geometry is a
persisted OSRM response included so the tutorial remains reproducible and never estimates
straight-line routes.

Upload all four CSV files together from **Library → New → Upload files**. Review that each
file routes to **Data table**, then follow the current walkthrough at
https://docs.lodgelabs.ai/getting-started/guided-walkthrough.
"""


def expected_outputs() -> dict[Path, bytes]:
    definition = json.loads(DEFINITION_PATH.read_text(encoding="utf-8"))
    outputs = {
        OUTPUT_DIRECTORY / table["source_filename"]: table_csv(table["rows"]).encode("utf-8")
        for table in definition["tables"]
    }
    outputs[README_PATH] = _readme().encode("utf-8")
    outputs[ARCHIVE_PATH] = deterministic_zip(outputs, FIXED_ZIP_TIMESTAMP)
    return outputs


def main() -> int:
    return run_export_cli(expected_outputs, ROOT, __doc__)


if __name__ == "__main__":
    raise SystemExit(main())
