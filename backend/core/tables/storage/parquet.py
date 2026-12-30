"""Shared Parquet write/read primitives for DataTable storage.

Both the per-table archive (``archive.py``) and the
per-transaction commit ledger (``transactions.py``) write
DataFrames as Parquet to the configured object-storage backend
and read them back. Their write+read sequences are byte-for-byte
identical except for the storage key. Centralising here so the
content-type, engine choice, and error-wrapping convention have
one source of truth — drift between the two used to be a real
risk because the inlined helpers had three independent error
paths each.

These helpers raise ``ParquetIOError`` on every failure mode so
callers can wrap a single exception type into their domain-
specific error class without inspecting library internals.
"""

from __future__ import annotations

import io
import logging
import random
import time
from collections.abc import Callable
from typing import IO, TYPE_CHECKING, Optional, Union

import pandas as pd

from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.tables.storage.parquet_cache import (
    _MAX_ENTRY_BYTES,
    get_cached_parquet_bytes,
    invalidate_cached_parquet_key,
    is_immutable_transaction_parquet_key,
    put_cached_parquet_bytes,
)

if TYPE_CHECKING:
    import pathlib

    import pyarrow as pa

logger = logging.getLogger(__name__)

_CONTENT_TYPE_PARQUET = "application/vnd.apache.parquet"

#: Attempts for one object put, and the base of the exponential backoff
#: between them. A put crosses metering admission (PostgreSQL), encryption and
#: the provider; any of those can fail transiently under load, and every
#: parquet key is written once under a fresh transaction id, so repeating the
#: put is idempotent. The total wait stays a few seconds because commit_snapshot
#: puts while its caller holds the table's write lock.
_PUT_ATTEMPTS = 3
_PUT_BACKOFF_SECONDS = 0.5
_sleep = time.sleep


class ParquetIOError(Exception):
    """Raised when a parquet write/read against object storage
    fails. Distinct error type so callers can map to their
    domain-specific exception (DataTableArchiveError,
    TransactionCommitError) without depending on pyarrow/boto3
    exception hierarchies."""


def _get_backend():
    """Lazy import + construction of the configured object-storage
    backend. Hoisted so a single try/except wraps the failure
    path for both writes and reads."""
    try:
        from backend.modules.object_storage.factory import get_object_storage

        return get_object_storage()
    except Exception as exc:
        logger.exception("Object-storage backend unavailable")
        raise ParquetIOError(
            "Object-storage backend unavailable; parquet IO cannot proceed."
        ) from exc


def _cause_chain(exc: BaseException) -> str:
    """Name every exception in ``exc``'s causal chain, outermost first.

    Class names only: messages from provider SDKs can carry bucket names,
    endpoints and signed URLs, and this text reaches run events and HTTP
    bodies. The names alone separate a provider outage (``HttpResponseError``)
    from a metering refusal (``AdmissionRefused``) or a database failure
    (``OperationalError <- DeadlockDetected``); the full traceback stays in
    the server log.
    """

    names: list[str] = []
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        names.append(type(current).__name__)
        current = current.__cause__ or current.__context__
    return " <- ".join(names)


def _is_permanent_put_failure(exc: BaseException) -> bool:
    """True when repeating the put cannot succeed: a policy refusal or a bad key."""

    from backend.core.tables.storage.tenant import DataTableTenantScopeError
    from backend.modules.metering.admission import AdmissionRefused
    from backend.modules.object_storage.quota import StorageQuotaExceededError
    from backend.modules.object_storage.tenant_scoped import UnscopedAccessError

    return isinstance(
        exc,
        (
            AdmissionRefused,
            DataTableTenantScopeError,
            StorageQuotaExceededError,
            UnscopedAccessError,
            TypeError,
            ValueError,
        ),
    )


def _put_with_retry(
    backend,
    key: str,
    payload: Callable[[], Union[bytes, IO[bytes]]],
) -> None:
    """Put ``payload()`` at ``key``, retrying transient failures with backoff.

    ``payload`` is called once per attempt so a streamed source is reopened
    rather than resumed mid-read; a file it opens is closed after the attempt.
    Raises :class:`ParquetIOError` naming the failure's exception chain once
    attempts run out or the failure is permanent.
    """

    for attempt in range(1, _PUT_ATTEMPTS + 1):
        try:
            data = payload()
            try:
                backend.put(key, data, content_type=_CONTENT_TYPE_PARQUET)
            finally:
                if not isinstance(data, (bytes, bytearray)):
                    data.close()
            return
        except Exception as exc:
            final = attempt == _PUT_ATTEMPTS or _is_permanent_put_failure(exc)
            if final:
                logger.exception(
                    "Parquet put failed for key=%s on attempt %d/%d", key, attempt, _PUT_ATTEMPTS
                )
                raise ParquetIOError(
                    f"Parquet put failed after {attempt} attempt(s): {_cause_chain(exc)}; "
                    "see server logs."
                ) from exc
            delay = _PUT_BACKOFF_SECONDS * 2 ** (attempt - 1) * (1 + random.random())
            logger.warning(
                "Parquet put failed for key=%s on attempt %d/%d (%s); retrying in %.2fs",
                key,
                attempt,
                _PUT_ATTEMPTS,
                _cause_chain(exc),
                delay,
                exc_info=True,
            )
            _sleep(delay)


def _is_missing(value: object) -> bool:
    """True for None and NaN, false for anything else.

    NaN matters more than it looks: pandas represents a missing string as
    float NaN, so a perfectly ordinary column of strings with gaps presents as
    holding two Python types. Counting NaN as a value marks such a column
    mixed and, worse, would write the literal text "nan" into every gap.
    """

    if value is None:
        return True
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        # pd.isna is elementwise for arrays and lists; those are values.
        return False


def _mixed_object_columns(df: pd.DataFrame) -> list[str]:
    """Object columns whose present values genuinely disagree on type.

    Numbers are one kind, because int and float together encode fine. A column
    holding lists or dicts is left alone: pyarrow stores those natively, and
    widening one would replace structure with its repr.
    """

    mixed: list[str] = []
    for column in df.columns:
        if df[column].dtype != object:
            continue
        kinds: set[str] = set()
        for value in df[column]:
            if _is_missing(value):
                continue
            if isinstance(value, (list, dict, tuple, set)):
                # Nested anywhere disqualifies the whole column, so stop here
                # and let the check below reject it.
                kinds.add("nested")
                break
            if isinstance(value, bool):
                kinds.add("bool")
            elif isinstance(value, (int, float)):
                kinds.add("number")
            else:
                kinds.add(type(value).__name__)
        # No early exit once two scalar kinds are seen. Stopping there was
        # wrong, not merely slow: a column like [1, "ground", [1, 2, 3]] would
        # have broken on the number/str disagreement, never reached the list,
        # and been widened, turning the list into the string "[1, 2, 3]" --
        # exactly the structure loss this function exists to prevent. The
        # whole column is scanned, which costs nothing worth saving on a path
        # that only runs after an encode has already failed.
        if len(kinds) > 1 and "nested" not in kinds:
            mixed.append(str(column))
    return mixed


def _widen_mixed_columns(df: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    """Copy of ``df`` with ``columns`` rendered as text, gaps still gaps."""

    widened = df.copy()
    for column in columns:
        widened[column] = widened[column].map(
            lambda value: None if _is_missing(value) else str(value)
        )
    return widened


# A longer frame is encoded this many rows at a time. Encoding it whole holds a
# second, Arrow copy of every column beside the frame.
ENCODE_SLICE_ROWS = 100_000


def _encode_parquet(df: pd.DataFrame, buf: io.BytesIO) -> None:
    if len(df) <= ENCODE_SLICE_ROWS:
        df.to_parquet(buf, engine="pyarrow", index=False)
        return
    import pyarrow as pa
    import pyarrow.parquet as pq

    # Types come from every row, so a slice that is all empty keeps its column's type.
    schema = pa.Schema.from_pandas(df, preserve_index=False)
    with pq.ParquetWriter(buf, schema) as writer:
        for start in range(0, len(df), ENCODE_SLICE_ROWS):
            rows = df.iloc[start : start + ENCODE_SLICE_ROWS]
            writer.write_table(pa.Table.from_pandas(rows, schema=schema, preserve_index=False))


def write_parquet_blob(df: pd.DataFrame, key: str) -> None:
    """Encode ``df`` as parquet via pyarrow and put it at ``key``.

    Encode and put are separate try/except blocks so the logger
    can attribute failures correctly — encode failures usually
    point at a malformed dtype in the frame; put failures point
    at the backend or network. Caller-facing messages stay
    generic so library-internal paths don't leak into HTTP
    response bodies.
    """
    buf = io.BytesIO()
    try:
        _encode_parquet(df, buf)
    except Exception as exc:
        # A JSON feed is under no obligation to keep a field one type. ADS-B
        # sends alt_baro as an integer for an aircraft in flight and the
        # string "ground" for one that has landed, and pyarrow refuses the
        # frame: "Could not convert 'ground' with type str: tried to convert
        # to int64". Failing the whole write loses every row of an otherwise
        # good sync because 19 of 483 disagreed, which is how a connector ends
        # up having never once succeeded.
        #
        # Widening the offending columns to text is lossless, because every
        # value survives as its own repr and gaps stay gaps. It runs only
        # after a failure, so a well-typed frame pays nothing for it, and only
        # the columns that actually disagree are touched, so a clean column
        # next to a dirty one keeps its type.
        mixed = _mixed_object_columns(df)
        if not mixed:
            logger.exception("Parquet encode failed for key=%s", key)
            raise ParquetIOError("Parquet encode failed; see server logs.") from exc
        logger.warning(
            "Parquet encode failed for key=%s; retrying with mixed-type "
            "column(s) widened to text: %s",
            key,
            ", ".join(mixed),
        )
        buf = io.BytesIO()
        try:
            _encode_parquet(_widen_mixed_columns(df, mixed), buf)
        except Exception:
            logger.exception(
                "Parquet encode failed for key=%s even after widening %s",
                key,
                ", ".join(mixed),
            )
            raise ParquetIOError("Parquet encode failed; see server logs.") from exc

    body = buf.getvalue()
    invalidate_cached_parquet_key(key)
    _put_with_retry(_get_backend(), key, lambda: body)


def put_parquet_file(src: "pathlib.Path", key: str) -> int:
    """Upload the parquet file at ``src`` to ``key`` and return its byte size.

    Streams the file handle into the backend, so a merged file written to
    scratch by the streaming writer never has to be read back into memory
    before it is stored. The inverse of :func:`fetch_parquet_blob_to_path`."""
    backend = _get_backend()
    try:
        size = src.stat().st_size
    except OSError as exc:
        logger.exception("Parquet read from src failed for key=%s src=%s", key, src)
        raise ParquetIOError("Parquet read from staging path failed; see server logs.") from exc
    invalidate_cached_parquet_key(key)
    _put_with_retry(backend, key, lambda: src.open("rb"))
    return size


def read_parquet_blob_as_arrow(key: str, *, columns: Optional[list[str]] = None) -> "pa.Table":
    """Fetch the parquet object at ``key`` and decode into an
    Arrow Table.

    Public sibling of :func:`read_parquet_blob` for callers that
    want the Arrow Table directly (the DuckDB query layer registers
    the result so DuckDB can scan it with native Arrow predicate +
    projection pushdown). Avoids the pandas round-trip the pandas-
    returning helper does.

    ``columns`` projects the decode to just those columns. Parquet is
    columnar, so a caller that needs one key column out of a table whose other
    columns hold megabyte HTML bodies skips decoding the bodies entirely --
    the difference between kilobytes and gigabytes on the upsert path. A
    requested column that does not exist raises the same ParquetIOError shape
    as any other decode failure; callers that must degrade softly should
    check the schema first.

    Failures map to :class:`ParquetIOError` so callers don't have
    to distinguish the boto3 / object-storage exception hierarchy
    from pyarrow's."""
    import pyarrow.parquet as pq

    backend = _get_backend()
    try:
        blob = backend.get(key)
    except Exception as exc:
        logger.exception("Parquet get failed for key=%s", key)
        raise ParquetIOError("Parquet read failed; see server logs.") from exc
    try:
        return pq.read_table(io.BytesIO(blob), columns=columns)
    except Exception as exc:
        logger.exception("Parquet decode failed for key=%s", key)
        raise ParquetIOError("Parquet decode failed; see server logs.") from exc


def read_parquet_blob_head(key: str, *, rows: int) -> "pa.Table":
    """The first ``rows`` rows of the object at ``key``, decoding no more than that."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    try:
        blob = _get_backend().get(key)
    except Exception as exc:
        logger.exception("Parquet get failed for key=%s", key)
        raise ParquetIOError("Parquet read failed; see server logs.") from exc
    try:
        source = pq.ParquetFile(io.BytesIO(blob))
        batches: list[pa.RecordBatch] = []
        remaining = rows
        if remaining > 0:
            for batch in source.iter_batches(batch_size=remaining):
                batches.append(batch.slice(0, remaining))
                remaining -= batches[-1].num_rows
                if remaining <= 0:
                    break
        if batches:
            return pa.Table.from_batches(batches)
        return source.schema_arrow.empty_table()
    except Exception as exc:
        logger.exception("Parquet decode failed for key=%s", key)
        raise ParquetIOError("Parquet decode failed; see server logs.") from exc


def read_parquet_blob(key: str, *, limit: Optional[int] = None) -> pd.DataFrame:
    """Fetch the parquet object at ``key`` and decode into a frame.

    When ``limit`` is set, slices at the pyarrow batch layer
    before materialising the DataFrame so a partial preview of a
    multi-GB historical snapshot doesn't pay the full decode
    cost. Without ``limit``, returns the full frame.
    """
    backend = _get_backend()
    try:
        blob = backend.get(key)
    except Exception as exc:
        logger.exception("Parquet get failed for key=%s", key)
        raise ParquetIOError("Parquet read failed; see server logs.") from exc

    if limit is None:
        return pd.read_parquet(io.BytesIO(blob), engine="pyarrow")

    # Slice at the pyarrow batch layer so we never materialise the
    # full table when the caller only wants the head.
    import pyarrow as pa
    import pyarrow.parquet as pq

    pf = pq.ParquetFile(io.BytesIO(blob))
    batches: list[pa.RecordBatch] = []
    remaining = limit
    for batch in pf.iter_batches(batch_size=min(remaining, 10_000)):
        if remaining <= 0:
            break
        if batch.num_rows <= remaining:
            batches.append(batch)
            remaining -= batch.num_rows
        else:
            batches.append(batch.slice(0, remaining))
            remaining = 0
    if not batches:
        return pf.read().to_pandas().head(0)
    return pa.Table.from_batches(batches).to_pandas()


def fetch_parquet_blob_to_path(key: str, dest: "pathlib.Path") -> int:
    """Fetch the parquet object at ``key`` and write the bytes
    directly to ``dest``. Returns the byte count written.

    Used by the transform executors to stage an input DataTable
    for a subprocess read: when the live transaction's blob is
    already a parquet file, copying bytes is zero-decode +
    zero-encode — the alternative (legacy ``SELECT *`` + pandas
    ``to_parquet``) was a full row materialisation. The blob
    stays opaque on this path; consumers that need the schema
    can read it back from the parquet file like any other.

    Both the network read (``backend.get``) and the local write
    are wrapped: an OSError on disk-full / permission /
    bad-path lands as a clean ``ParquetIOError`` with a generic
    message, so caller error wrapping doesn't have to handle a
    second exception type.
    """
    backend = _get_backend()
    tenant_id = get_tenant_id()
    cached = get_cached_parquet_bytes(backend, tenant_id, key)
    if cached is not None:
        try:
            with dest.open("wb") as handle:
                handle.write(cached)
            return len(cached)
        except OSError as exc:
            logger.exception("Parquet write to dest failed for key=%s dest=%s", key, dest)
            raise ParquetIOError("Parquet write to staging path failed; see server logs.") from exc
    # ``download_to`` streams into the file; cloud + filesystem backends
    # override it specifically to avoid buffering the whole blob. ``get``
    # would hold the entire object in memory just to write it straight back
    # out, which is the opposite of what a staging fetch wants.
    try:
        with dest.open("wb") as handle:
            written = backend.download_to(key, handle)
    except OSError as exc:
        logger.exception("Parquet write to dest failed for key=%s dest=%s", key, dest)
        raise ParquetIOError("Parquet write to staging path failed; see server logs.") from exc
    except Exception as exc:
        logger.exception("Parquet get failed for key=%s", key)
        raise ParquetIOError("Parquet read failed; see server logs.") from exc
    if is_immutable_transaction_parquet_key(key) and 0 < written <= _MAX_ENTRY_BYTES:
        try:
            put_cached_parquet_bytes(backend, tenant_id, key, dest.read_bytes())
        except OSError:
            pass
    return written


__all__ = [
    "ParquetIOError",
    "fetch_parquet_blob_to_path",
    "put_parquet_file",
    "read_parquet_blob",
    "read_parquet_blob_as_arrow",
    "write_parquet_blob",
]
