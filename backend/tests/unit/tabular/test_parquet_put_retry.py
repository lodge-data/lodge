"""Parquet puts retry transient storage failures and name what failed.

Managed-pipeline function outputs could fail with only
"TransactionCommitError: Parquet put failed; see server logs." and the worker
log holding the traceback was discarded at the next deploy. An identical
re-run succeeded, so the failure was transient and a retry would have
absorbed it; and the message said nothing about which layer failed.
"""

from __future__ import annotations

import io
import uuid

import pandas as pd
import pytest

import backend.core.tables.storage.parquet as parquet_mod
from backend.core.tables.storage.parquet import (
    ParquetIOError,
    put_parquet_file,
    write_parquet_blob,
)
from backend.core.tables.transactions.staging import CommitTarget, stage_parquet
from backend.core.tables.transactions.types import TransactionCommitError
from backend.models.tables.data_tables import STORAGE_FORMAT_NATIVE
from backend.modules.object_storage.base import ObjectStorageError
from backend.modules.object_storage.quota import StorageQuotaExceededError

_SECRET = "https://leaky-account.blob.core.windows.net/leaky-container?sig=abc"


class _ProviderError(Exception):
    """Stands in for a provider SDK error whose text carries configuration."""


class _FlakyBackend:
    """Fails the first ``failures`` puts, then stores."""

    def __init__(self, failures: int, error: Exception | None = None) -> None:
        self.failures = failures
        self.error = error
        self.attempts = 0
        self.stored: dict[str, bytes] = {}

    def put(self, key, data, *, content_type=None):
        self.attempts += 1
        body = data if isinstance(data, bytes) else data.read()
        if self.attempts <= self.failures:
            if self.error is not None:
                raise self.error
            try:
                raise _ProviderError(_SECRET)
            except _ProviderError as cause:
                raise ObjectStorageError(f"upload failed: {_SECRET}") from cause
        self.stored[key] = body


@pytest.fixture
def sleeps(monkeypatch) -> list[float]:
    recorded: list[float] = []
    monkeypatch.setattr(parquet_mod, "_sleep", recorded.append)
    return recorded


def _use(monkeypatch, backend) -> None:
    import backend.modules.object_storage.factory as factory_mod

    monkeypatch.setattr(factory_mod, "get_object_storage", lambda: backend)


def _frame() -> pd.DataFrame:
    return pd.DataFrame({"hour": [1, 2, 3], "mw": [10.5, 11.0, 9.75]})


def test_transient_put_failure_is_retried(monkeypatch, sleeps) -> None:
    backend = _FlakyBackend(failures=2)
    _use(monkeypatch, backend)

    write_parquet_blob(_frame(), "datatables/p/t/tx.parquet")

    assert backend.attempts == 3
    assert len(sleeps) == 2 and sleeps[0] < sleeps[1]
    stored = io.BytesIO(backend.stored["datatables/p/t/tx.parquet"])
    assert pd.read_parquet(stored).equals(_frame())


def test_exhausted_retries_name_the_cause_without_its_text(monkeypatch, sleeps) -> None:
    backend = _FlakyBackend(failures=10)
    _use(monkeypatch, backend)

    with pytest.raises(ParquetIOError) as excinfo:
        write_parquet_blob(_frame(), "datatables/p/t/tx.parquet")

    message = str(excinfo.value)
    assert backend.attempts == parquet_mod._PUT_ATTEMPTS
    assert "after 3 attempt(s)" in message
    assert "ObjectStorageError <- _ProviderError" in message
    assert "leaky" not in message
    assert isinstance(excinfo.value.__cause__, ObjectStorageError)


def test_permanent_refusal_is_not_retried(monkeypatch, sleeps) -> None:
    backend = _FlakyBackend(failures=10, error=StorageQuotaExceededError("capacity"))
    _use(monkeypatch, backend)

    with pytest.raises(ParquetIOError, match="StorageQuotaExceededError"):
        write_parquet_blob(_frame(), "datatables/p/t/tx.parquet")

    assert backend.attempts == 1
    assert sleeps == []


def test_streamed_file_is_reopened_for_each_attempt(monkeypatch, sleeps, tmp_path) -> None:
    src = tmp_path / "merged.parquet"
    _frame().to_parquet(src, index=False)
    backend = _FlakyBackend(failures=1)
    _use(monkeypatch, backend)

    size = put_parquet_file(src, "datatables/p/t/merged.parquet")

    assert backend.attempts == 2
    assert backend.stored["datatables/p/t/merged.parquet"] == src.read_bytes()
    assert size == src.stat().st_size


def test_function_output_commit_error_carries_the_cause(monkeypatch, sleeps) -> None:
    """The production error surfaced through staging as TransactionCommitError."""

    backend = _FlakyBackend(failures=10)
    _use(monkeypatch, backend)
    target = CommitTarget(
        datatable_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        storage_format=STORAGE_FORMAT_NATIVE,
    )

    with pytest.raises(TransactionCommitError) as excinfo:
        stage_parquet(_frame(), target)

    assert "Parquet put failed after 3 attempt(s): ObjectStorageError <- _ProviderError" in str(
        excinfo.value
    )
    assert "leaky" not in str(excinfo.value)
