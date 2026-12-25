from pathlib import Path

import pytest

from backend.core.tables.storage import archive_stream
from backend.scripts.benchmarks.benchmark_materialization_prepare import _source


def test_archive_benchmark_rejects_the_project_storage_reader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = tmp_path / "fixture.parquet"
    fixture.touch()
    monkeypatch.setattr(archive_stream, "fetch_parquet_blob_to_path", lambda *_: 0)
    with pytest.raises(RuntimeError, match="local fixture reader"):
        _source(fixture, [], archive=True)
