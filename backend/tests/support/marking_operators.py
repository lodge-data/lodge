"""Real tenant-scoped marking operator setup and ordinary runtime readers."""

import uuid
from contextlib import contextmanager

from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements
from backend.tests.support.historical_access import insert_at_revision


def settle_markings(owner_engine):
    """Run queued marking propagation to publication, as the governance worker does."""
    from backend.modules.permissions.data_access import work
    from backend.modules.permissions.data_access.governance_worker import _run_batch

    # Historical 0704 schemas have no later storage-cleanup receiver. Claim
    # this adapter only; sealed-removal tests retain control of their own jobs.
    while True:
        with Session(owner_engine) as session:
            rows = session.execute(
                text(
                    "UPDATE access_work SET status='running',attempts=attempts+1,"
                    "started_at=coalesce(started_at,now()),lease_until=now()+interval '5 minutes' "
                    "WHERE id IN (SELECT id FROM access_work WHERE kind='source_propagate' "
                    "AND (status='queued' OR (status='running' AND lease_until<now())) "
                    "ORDER BY created_at LIMIT 200 FOR UPDATE SKIP LOCKED) "
                    f"RETURNING {work._ITEM_COLUMNS}"
                )
            ).all()
            items = [work.WorkItem(*row) for row in rows]
            session.commit()
        if not items:
            break
        _run_batch(lambda: Session(owner_engine), items)
    with Session(owner_engine) as session:
        failed = session.execute(
            text(
                "SELECT w.id,d.error_text FROM access_work w LEFT JOIN "
                "lodge_private.access_work_diagnostics d ON d.work_id=w.id "
                "WHERE w.kind='source_propagate' AND w.status='failed'"
            )
        ).all()
    assert not failed, f"marking propagation failed: {failed}"


@contextmanager
def _as(engine, f, actor=None):
    with tenant_scope(f.tenant), principal_scope(actor or f.principal), Session(engine) as session:
        yield session


def _setup(owner, f, *, flags=("assign", "remove", "grant"), sealed=False, hidden=False):
    with Session(owner) as session:
        entity = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="record",
            canonical_name="Confidential source title",
            properties={"secret": "Complete protected field"},
        )
        # Historical scenarios reuse this setup on schemas without the newest columns.
        insert_at_revision(session, entity)
        if sealed:
            original = f.marking
            f.marking = uuid.uuid4()
            session.execute(
                text(
                    "INSERT INTO access_keys(id,tenant_id,project_id,dimension_id,"
                    "value,name,sealed) "
                    "SELECT :key,tenant_id,project_id,dimension_id,:value,'Sealed',true "
                    "FROM access_keys WHERE id=:original"
                ),
                {"key": f.marking, "original": original, "value": str(f.marking)},
            )
        session.execute(
            text(
                "INSERT INTO access_key_authorities(tenant_id,project_id,dimension_id,key_id,"
                "holder_kind,holder_id,may_grant,may_assign,may_remove) "
                "SELECT :t,:p,dimension_id,id,'user',:actor,:g,:a,:r FROM access_keys WHERE id=:key"
            ),
            {
                "t": f.tenant,
                "p": f.project,
                "actor": uuid.UUID(f.principal.principal_id),
                "key": f.marking,
                "g": "grant" in flags,
                "a": "assign" in flags,
                "r": "remove" in flags,
            },
        )
        if hidden:
            requirement = intern_requirements(
                session, f.project, AccessRequirements(markings=frozenset({f.marking}))
            )
            session.execute(
                text("UPDATE entities SET own_access_tuple_id=:tuple WHERE id=:id"),
                {"tuple": requirement, "id": entity.id},
            )
        identifier = entity.id
        session.commit()
    return identifier


def _count(engine, f, identifier):
    with _as(engine, f) as session:
        return session.scalar(
            text("SELECT count(*) FROM entities WHERE id=:id"), {"id": identifier}
        )
