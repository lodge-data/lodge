"""Bounded mutation generations retain complete value proofs across worker phases."""

from uuid import UUID

from sqlmodel import select

from backend.core.ontology.branch_visibility import owned_by_clause, owner_of
from backend.models.tables.tabular_timeseries_sources import EntityTimeSeriesSourceRef
from backend.modules.ontology.tabular_mapping.materialization.recovery_cache_generation import (
    cache_generation_schema_revision,
    lock_cache_generation,
    lock_cache_generations,
)


class TimelineCacheFence:
    """Attempt-local counts and guarded revisions contain no values or completion proof."""

    def __init__(self, db, check_cancel):
        self.db, self.check_cancel = db, check_cancel
        self.failed = self.sealed = self.verified = False
        self.schema_revision = self.active_source = self.active_guard = None
        self.final_session = self.final_transaction = self.final_savepoint = None
        db.execute("""
            CREATE TABLE cache_groups (
                source BLOB PRIMARY KEY, entity BLOB NOT NULL, generation INTEGER NOT NULL,
                revision TEXT NOT NULL, normalized INTEGER, legacy INTEGER
            ) WITHOUT ROWID
        """)

    def _check(self):
        if self.failed:
            raise ValueError("Discard the failed timeline cache fence")
        self.check_cancel()

    def begin_source(self, session, *, mapping, binding):
        """Acquire a scoped generation before any cached value is compared."""
        self._check()
        if self.sealed:
            raise ValueError("Timeline cache generations are already sealed")
        # Match the existing source lock order before a cache writer can wait
        # on our generation while retaining a source FK key-share lock.
        source = session.exec(
            select(EntityTimeSeriesSourceRef)
            .where(
                EntityTimeSeriesSourceRef.id == binding["source_id"],
                EntityTimeSeriesSourceRef.entity_id == binding["entity_id"],
                EntityTimeSeriesSourceRef.mapping_id == mapping.id,
                EntityTimeSeriesSourceRef.datatable_id == mapping.datatable_id,
                EntityTimeSeriesSourceRef.project_id == mapping.project_id,
                EntityTimeSeriesSourceRef.tenant_id == mapping.tenant_id,
                owned_by_clause(EntityTimeSeriesSourceRef, owner_of(mapping, session=session)),
            )
            .with_for_update()
        ).one_or_none()
        if source is None:
            raise ValueError("Timeline cache source is outside its recovery scope")
        guard = lock_cache_generation(
            session, mapping=mapping, entity_id=binding["entity_id"], create=True
        )
        if self.schema_revision is None:
            self.schema_revision = cache_generation_schema_revision(session)
        scope = (mapping.id, mapping.project_id, mapping.tenant_id, mapping.project_branch_id)
        if self.active_guard is not None and scope != self.scope:
            raise ValueError("Timeline cache generation scope changed")
        self.scope = scope
        self.mapping, self.session = mapping, session
        self.active_source, self.active_guard = binding["source_id"], guard
        self.db.execute(
            "INSERT INTO cache_groups(source,entity,generation,revision) VALUES (?,?,?,?)",
            (
                UUID(str(binding["source_id"])).bytes,
                UUID(str(binding["entity_id"])).bytes,
                *guard.revision,
            ),
        )
        self.db.commit()
        if self.db.execute("SELECT count(*) FROM cache_groups").fetchone()[0] > 4000:
            self.failed = True
            raise ValueError("Timeline cache witness sources exceed their bound")
        return guard

    def require_source(self, session, *, mapping, binding):
        self._check()
        if self.sealed:
            self.require_final_transaction(session)
        elif self.active_guard is None or binding["source_id"] != self.active_source:
            raise ValueError("Timeline cache values have no active generation guard")
        else:
            self.active_guard.require_held(session, mapping, binding["entity_id"])

    def record_count(self, kind, source_id, count):
        self._check()
        if (
            self.sealed
            or kind not in {"normalized", "legacy"}
            or type(count) is not int
            or not 0 <= count <= 1024
        ):
            self.failed = True
            raise ValueError("Invalid timeline cache witness group")
        self.require_source(
            self.session,
            mapping=self.mapping,
            binding=dict(source_id=source_id, entity_id=self.active_guard.entity_id),
        )
        changed = self.db.execute(
            f"UPDATE cache_groups SET {kind}=? WHERE source=? AND {kind} IS NULL",
            (count, UUID(str(source_id)).bytes),
        ).rowcount
        if changed != 1:
            self.failed = True
            raise ValueError("Timeline cache witness group was already recorded")
        self.db.commit()

    def seal(self, source_ids):
        self._check()
        rows = self.db.execute("SELECT source,normalized,legacy FROM cache_groups").fetchall()
        expected = {UUID(str(key)).bytes for key in source_ids}
        if (
            self.sealed
            or not 0 < len(expected) <= 4000
            or len(expected) != len(source_ids)
            or {row[0] for row in rows} != expected
            or any(row[1] is None or row[2] is None for row in rows)
        ):
            self.failed = True
            raise ValueError("Timeline cache witness coverage is incomplete")
        self.sealed = True

    def counts(self, source_id):
        self._check()
        row = self.db.execute(
            "SELECT normalized,legacy FROM cache_groups WHERE source=?",
            (UUID(str(source_id)).bytes,),
        ).fetchone()
        if not self.sealed or row is None:
            raise ValueError("Timeline cache witnesses are not sealed or source is absent")
        return dict(zip(("normalized", "legacy"), row, strict=True))

    def require_final_transaction(self, session):
        if not self.verified:
            raise ValueError("Timeline cache generation fence has not completed")
        if session is not self.final_session:
            raise ValueError("Timeline cache generation fence belongs to another session")
        if (
            not session.in_transaction()
            or session.get_transaction() is not self.final_transaction
            or session.get_nested_transaction() is not self.final_savepoint
        ):
            raise ValueError("Timeline cache generation fence lost its final transaction")

    def verify(self, session, *, mapping, progress_callback):
        """Retain shared generation locks through the caller's bounded final publication."""
        self._check()
        if (
            not self.sealed
            or (mapping.id, mapping.project_id, mapping.tenant_id, mapping.project_branch_id)
            != self.scope
            or cache_generation_schema_revision(session) != self.schema_revision
        ):
            raise ValueError("Timeline cache mutation tracking changed during verification")
        rows = self.db.execute(
            "SELECT entity,generation,revision FROM cache_groups ORDER BY entity,source"
        ).fetchall()
        verified = 0
        try:
            for index in range(0, len(rows), 32):
                page = rows[index : index + 32]
                guards = lock_cache_generations(
                    session, mapping=mapping, entity_ids=[UUID(bytes=row[0]) for row in page]
                )
                if any(guards[UUID(bytes=row[0])].revision != tuple(row[1:]) for row in page):
                    raise ValueError("Timeline cache output changed after value verification")
                verified += len(page)
                self._check()
                progress_callback(verified, len(rows))
            if cache_generation_schema_revision(session) != self.schema_revision:
                raise ValueError(
                    "Timeline cache mutation tracking changed during final verification"
                )
            self.final_session, self.final_transaction = session, session.get_transaction()
            self.final_savepoint = session.get_nested_transaction()
            self.verified = True
            return verified
        except BaseException:
            self.failed = True
            raise
