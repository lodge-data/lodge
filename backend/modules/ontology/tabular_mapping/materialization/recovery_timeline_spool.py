"""Ephemeral, size-limited evidence for exact ordered timeline comparisons."""

import json
import sqlite3
from contextlib import contextmanager
from itertools import zip_longest
from pathlib import Path


class TimelineDigestSpool:
    """Store bounded source evidence, never a durable completion certificate."""

    def __init__(self, connection, *, max_rows, check_cancel):
        self.db = connection
        self.max_rows = max_rows
        self.check_cancel = check_cancel
        self.rows = 0
        self.last_ordinal = -1
        self.sealed = False
        self.failed = False

    def _check(self):
        if self.failed:
            raise ValueError("Discard the failed timeline proof")
        self.check_cancel()

    def append(self, rows):
        """Append a bounded page of (identity, observed microseconds, ordinal, digest)."""
        self._check()
        if self.sealed or not 0 < len(rows) <= 2048 or self.rows + len(rows) > self.max_rows:
            self.failed = True
            raise ValueError("Timeline evidence is sealed or exceeds its row bound")
        try:
            ordinal = self.last_ordinal
            for identity, observed, next_ordinal, digest in rows:
                if (
                    not isinstance(identity, str)
                    or not 0 < len(identity) <= 512
                    or (
                        observed is not None
                        and (type(observed) is not int or not -(2**63) <= observed < 2**63)
                    )
                    or type(next_ordinal) is not int
                    or not ordinal < next_ordinal < 2**63
                    or not isinstance(digest, bytes)
                    or len(digest) != 32
                ):
                    raise ValueError("Invalid ordered timeline evidence")
                ordinal = next_ordinal
            self.db.executemany("INSERT INTO observations VALUES (?,?,?,?)", rows)
            self.db.executemany(
                "INSERT OR IGNORE INTO identities (identity,verified) VALUES (?,0)",
                ((row[0],) for row in rows),
            )
            self.db.commit()
            self.rows += len(rows)
            self.last_ordinal = ordinal
            self._check()
        except BaseException:
            self.failed = True
            raise

    def record_entity_evidence(self, identity, *, representative=None, shadows=None):
        """Retain bounded source-derived inputs, not an entity completion certificate."""
        self._check()
        if (representative is None) == (shadows is None):
            raise ValueError("Supply exactly one source-derived entity value")
        field, value = (
            ("representative", representative)
            if representative is not None
            else ("shadows", shadows)
        )
        try:
            if (field == "shadows") != self.sealed:
                raise ValueError("Entity evidence phase does not match source completeness")
            if not isinstance(value, dict):
                raise ValueError("Entity evidence must be an object")
            encoded = json.dumps(
                value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            )
            if len(encoded.encode("utf-8")) > 256 * 1024:
                raise ValueError("Entity evidence exceeds its payload bound")
            changed = self.db.execute(
                f"UPDATE identities SET {field}=? WHERE identity=? AND {field} IS NULL",
                (encoded, identity),
            ).rowcount
            if changed != 1:
                raise ValueError("Entity source evidence is absent or already recorded")
            self.db.commit()
        except BaseException:
            self.failed = True
            raise

    def entity_evidence(self, identity):
        self._check()
        row = self.db.execute(
            "SELECT representative,shadows FROM identities WHERE identity=?", (identity,)
        ).fetchone()
        if row is None or any(value is None for value in row):
            raise ValueError("Entity source evidence is incomplete")
        return tuple(json.loads(value) for value in row)

    def seal(self):
        """Freeze collected evidence; the caller must separately prove source exhaustion."""
        self._check()
        self.sealed = True

    def compare(self, identity, observations):
        """Compare one packed representation, including duplicates and timestamp tie order.

        A source can have both legacy and matrix representations. Both may be
        compared, but they account for just one source identity in coverage.
        """
        self._check()
        if not self.sealed:
            self.failed = True
            raise ValueError("Timeline evidence must be sealed before comparison")
        cursor = None
        try:
            if (
                self.db.execute(
                    "SELECT 1 FROM identities WHERE identity=? AND released=0", (identity,)
                ).fetchone()
                is None
            ):
                raise ValueError("Cached timeline has no matching source identity")
            cursor = self.db.execute(
                "SELECT observed,digest FROM observations WHERE identity=? "
                "ORDER BY observed IS NULL,observed,ordinal",
                (identity,),
            )
            missing = object()
            count = 0
            for source, cached in zip_longest(cursor, observations, fillvalue=missing):
                if count % 128 == 0:
                    self._check()
                if (
                    source is missing
                    or cached is missing
                    or not isinstance(cached, tuple)
                    or len(cached) != 2
                    or (cached[0] is not None and type(cached[0]) is not int)
                    or not isinstance(cached[1], bytes)
                    or len(cached[1]) != 32
                    or source != cached
                ):
                    raise ValueError("Cached timeline values, count or order differ from source")
                count += 1
            self._check()
            self.db.execute("UPDATE identities SET verified=1 WHERE identity=?", (identity,))
            self.db.commit()
            return count
        except BaseException:
            self.failed = True
            raise
        finally:
            if cursor is not None:
                cursor.close()

    def release_verified_evidence(self, identity):
        """Reuse scratch pages only after all representations of this identity passed."""
        self._check()
        try:
            if not self.sealed:
                raise ValueError("Timeline source evidence is not sealed")
            changed = self.db.execute(
                "UPDATE identities SET representative=NULL,shadows=NULL,released=1 "
                "WHERE identity=? AND verified=1 AND released=0",
                (identity,),
            ).rowcount
            if changed != 1:
                raise ValueError("Timeline source evidence is unverified or already released")
            self.db.execute("DELETE FROM observations WHERE identity=?", (identity,))
            self.db.commit()
        except BaseException:
            self.failed = True
            raise

    def require_coverage(self):
        """All collected identities must have a fully compared cache representation."""
        self._check()
        if not self.sealed:
            raise ValueError("Timeline evidence has not been sealed")
        total, checked = self.db.execute(
            "SELECT count(*),coalesce(sum(verified),0) FROM identities"
        ).fetchone()
        if total != checked:
            raise ValueError("Current caches do not cover every source identity")
        return {"identities": total, "observations": self.rows}


@contextmanager
def timeline_digest_spool(path: Path, *, max_rows, max_bytes, check_cancel):
    """Use an exclusive temporary file inside the caller's reserved scratch directory."""
    if (
        type(max_rows) is not int
        or not 1 <= max_rows <= 4_000_000
        or type(max_bytes) is not int
        or not 32768 <= max_bytes <= 256 * 1024**2
        or not callable(check_cancel)
    ):
        raise ValueError("Timeline evidence requires explicit bounded scratch and row capacity")
    check_cancel()
    path.touch(exist_ok=False)
    db = None
    try:
        # The owned spool has one consumer: the caller, or DuckDB's Arrow
        # reader while the caller is blocked inside execute(). Never share it
        # with an independent concurrent reader or writer.
        db = sqlite3.connect(path, check_same_thread=False)
        db.execute("PRAGMA page_size=4096")
        # Rebuilt after every interrupted attempt; this file never certifies a run.
        db.execute("PRAGMA journal_mode=OFF")
        db.execute("PRAGMA synchronous=OFF")
        db.execute("PRAGMA cache_size=-8192")
        db.execute(f"PRAGMA max_page_count={max_bytes // 4096}")
        db.execute(
            "CREATE TABLE observations (identity TEXT,observed INTEGER,"
            "ordinal INTEGER PRIMARY KEY,digest BLOB)"
        )
        db.execute(
            "CREATE INDEX ordered_values ON observations"
            "(identity,observed IS NULL,observed,ordinal)"
        )
        db.execute(
            "CREATE TABLE identities (identity TEXT PRIMARY KEY,"
            "verified INTEGER NOT NULL,representative TEXT,shadows TEXT,"
            "released INTEGER NOT NULL DEFAULT 0) WITHOUT ROWID"
        )
        yield TimelineDigestSpool(db, max_rows=max_rows, check_cancel=check_cancel)
    finally:
        if db is not None:
            db.close()
        path.unlink(missing_ok=True)
