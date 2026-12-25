"""Attempt-local identity coverage and page fences in the admitted graph spool."""

import sqlite3
from uuid import UUID


class SourceOutputProof:
    """Retain compact verification witnesses, never copied historical completion."""

    def __init__(self, graph, check_cancel):
        self.db = graph.db
        self.check_cancel = check_cancel
        self.db.executescript("""
            CREATE TABLE output_bindings(
                row_key BLOB PRIMARY KEY, entity BLOB UNIQUE NOT NULL,
                contribution BLOB UNIQUE NOT NULL, source BLOB UNIQUE NOT NULL
            ) WITHOUT ROWID;
            CREATE TABLE output_claims(id BLOB PRIMARY KEY) WITHOUT ROWID;
            CREATE TABLE output_relationships(id BLOB PRIMARY KEY) WITHOUT ROWID;
            CREATE TABLE relationship_pages(
                ordinal INTEGER PRIMARY KEY, after_key TEXT NOT NULL,
                next_key TEXT NOT NULL, count INTEGER NOT NULL, revision TEXT NOT NULL
            );
            CREATE TABLE entity_pages(
                ordinal INTEGER PRIMARY KEY, bindings BLOB NOT NULL,
                claims BLOB NOT NULL, revision TEXT NOT NULL
            );
        """)
        self.failed = False
        self.pages = 0
        self.entities = 0
        self.claims = 0
        self.relationships = 0
        self.graph_pages = 0
        self.graph_cursor = ""

    def _check(self):
        if self.failed:
            raise ValueError("Source output proof is invalid after a failed page")
        self.check_cancel()

    def record_entity_page(self, rows, claim_ids, revision):
        """Record only after source values/claims and their locked revisions pass."""
        if not 0 < len(rows) <= 128 or len(claim_ids) > 10_000 or len(revision) != 64:
            raise ValueError("Source proof requires bounded verified entity pages")
        self._check()
        bindings = [
            {key: str(row[key]) for key in ("row_key", "entity_id", "contribution_id", "source_id")}
            for row in rows
        ]
        keys = [bytes.fromhex(row["row_key"]) for row in bindings]
        if any(len(key) != 32 for key in keys):
            raise ValueError("Source proof requires canonical row keys")
        try:
            self.db.executemany(
                "INSERT INTO output_bindings VALUES (?,?,?,?)",
                [
                    (
                        bytes.fromhex(row["row_key"]),
                        UUID(row["entity_id"]).bytes,
                        UUID(row["contribution_id"]).bytes,
                        UUID(row["source_id"]).bytes,
                    )
                    for row in bindings
                ],
            )
            self.db.executemany(
                "INSERT INTO output_claims VALUES (?)",
                [(UUID(str(key)).bytes,) for key in claim_ids],
            )
            self.db.execute(
                "INSERT INTO entity_pages VALUES (?,?,?,?)",
                (
                    self.pages,
                    b"".join(keys),
                    b"".join(UUID(str(key)).bytes for key in claim_ids),
                    revision,
                ),
            )
            self.db.commit()
        except (sqlite3.IntegrityError, ValueError) as exc:
            self.failed = True
            self.db.rollback()
            raise ValueError("Source proof repeats or corrupts an output binding") from exc
        self.pages += 1
        self.entities += len(rows)
        self.claims += len(claim_ids)
        self._check()

    def verify_source_coverage(self, expected_entities):
        """Require a bijection with identities collected from the complete source."""
        self._check()
        count = self.db.execute("SELECT count(*) FROM sources").fetchone()[0]
        mismatch = self.db.execute("""
            SELECT EXISTS(SELECT 1 FROM sources s LEFT JOIN output_bindings b
                          ON b.row_key=s.key WHERE b.row_key IS NULL)
                OR EXISTS(SELECT 1 FROM output_bindings b LEFT JOIN sources s
                          ON s.key=b.row_key WHERE s.key IS NULL)
        """).fetchone()[0]
        if count != expected_entities or count != self.entities or mismatch:
            raise ValueError("Verified entity identities do not cover the complete source")

    def entity_pages(self):
        cursor = self.db.execute(
            "SELECT bindings,claims,revision FROM entity_pages ORDER BY ordinal"
        )
        for bindings, claims, revision in cursor:
            self._check()
            keys = [bindings[offset : offset + 32] for offset in range(0, len(bindings), 32)]
            if not 0 < len(keys) <= 128 or len(bindings) % 32 or len(claims) % 16:
                raise ValueError("Source proof contains an invalid packed revision page")
            rows = self.db.execute(
                "SELECT row_key,entity,contribution,source FROM output_bindings WHERE row_key IN ("
                + ",".join("?" for _ in keys)
                + ") ORDER BY row_key",
                keys,
            ).fetchall()
            if len(rows) != len(keys):
                raise ValueError("Source proof lost a recorded entity binding")
            yield (
                [
                    dict(
                        row_key=key.hex(),
                        entity_id=str(UUID(bytes=entity)),
                        contribution_id=str(UUID(bytes=contribution)),
                        source_id=str(UUID(bytes=source)),
                    )
                    for key, entity, contribution, source in rows
                ],
                [
                    str(UUID(bytes=claims[offset : offset + 16]))
                    for offset in range(0, len(claims), 16)
                ],
                revision,
            )

    def require_relationship_sources(self, observations):
        """Edges may reference only independently verified source entity bindings."""
        if not 0 < len(observations) <= 2000:
            raise ValueError("Relationship source proof requires bounded pages")
        for row in observations:
            self._check()
            source = row["source"]
            found = self.db.execute(
                "SELECT entity,contribution FROM output_bindings WHERE row_key=?",
                (bytes.fromhex(source["row_key"]),),
            ).fetchone()
            if found != (UUID(str(source["entity_id"])).bytes, UUID(str(source["id"])).bytes):
                raise ValueError("Relationship source lies outside verified entity coverage")

    def record_relationship_page(self, observations, revision):
        """Record only after current provenance and complete source-pair matching."""
        if not 0 < len(observations) <= 2000 or len(revision) != 64:
            raise ValueError("Source proof requires bounded verified graph pages")
        self.require_relationship_sources(observations)
        ids = [str(UUID(row["id"])) for row in observations]
        if ids != sorted(ids) or ids[0] <= self.graph_cursor:
            raise ValueError("Relationship proof pages are not a monotone traversal")
        try:
            self.db.executemany(
                "INSERT INTO output_relationships VALUES (?)", [(UUID(key).bytes,) for key in ids]
            )
            self.db.execute(
                "INSERT INTO relationship_pages VALUES (?,?,?,?,?)",
                (
                    self.graph_pages,
                    self.graph_cursor,
                    ids[-1],
                    len(ids),
                    revision,
                ),
            )
            self.db.commit()
        except sqlite3.IntegrityError as exc:
            self.failed = True
            self.db.rollback()
            raise ValueError("Source proof repeats a relationship") from exc
        self.relationships += len(ids)
        self.graph_pages += 1
        self.graph_cursor = ids[-1]
        self._check()

    def relationship_pages(self):
        cursor = self.db.execute(
            "SELECT after_key,next_key,count,revision FROM relationship_pages ORDER BY ordinal"
        )
        for row in cursor:
            self._check()
            yield row

    def coverage(self, kind):
        """Stream exact verified IDs in the order used by indexed reverse coverage."""
        self._check()
        if kind == "entities":
            cursor = self.db.execute(
                "SELECT row_key,contribution,entity FROM output_bindings ORDER BY row_key"
            )
            for key, contribution, entity in cursor:
                self._check()
                yield key.hex(), str(UUID(bytes=contribution)), str(UUID(bytes=entity))
        elif kind in {"relationships", "claims"}:
            cursor = self.db.execute(f"SELECT id FROM output_{kind} ORDER BY id")
            for (value,) in cursor:
                self._check()
                yield (str(UUID(bytes=value)),)
        else:
            raise ValueError("Unsupported source coverage kind")
