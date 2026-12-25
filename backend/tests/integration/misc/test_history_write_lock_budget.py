"""Source writes take history locks only for sources that have saved history.

Every advisory lock a transaction takes occupies a slot in Postgres' shared lock
table until commit. A per-row lock on ordinary writes would make a bulk load fail
with "out of shared memory" once it touches more rows than that table holds.
"""

from sqlalchemy import text
from sqlmodel import Session

from backend.models.documents.documents import Document, DocumentChunk
from backend.models.knowledge.entities import Entity
from backend.modules.versions.core.service import create_version
from backend.tests.support.data_access import access_fixture as access_fixture

_ROWS = 1_000
_ADVISORY_LOCKS = (
    "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND pid = pg_backend_pid()"
)


def test_bulk_writes_without_saved_history_take_no_advisory_locks(owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        entities = [
            Entity(
                project_id=f.project,
                tenant_id=f.tenant,
                entity_type="record",
                canonical_name=f"Bulk {number}",
            )
            for number in range(_ROWS)
        ]
        document = Document(
            project_id=f.project, tenant_id=f.tenant, title="Bulk", source_path="bulk.txt"
        )
        session.add_all([*entities, document])
        session.flush()
        root_locks = session.execute(
            text(
                "SELECT classid::bigint,objid::bigint,objsubid FROM pg_locks "
                "WHERE locktype='advisory' AND pid=pg_backend_pid()"
            )
        ).all()
        session.add_all(
            [
                DocumentChunk(
                    document_id=document.id,
                    tenant_id=f.tenant,
                    chunk_index=number,
                    content=f"Chunk {number}",
                )
                for number in range(_ROWS)
            ]
        )
        session.flush()
        child_locks = session.execute(
            text(
                "SELECT classid::bigint,objid::bigint,objsubid FROM pg_locks "
                "WHERE locktype='advisory' AND pid=pg_backend_pid()"
            )
        ).all()
        session.execute(
            text("DELETE FROM entities WHERE id = ANY(:ids)"), {"ids": [e.id for e in entities]}
        )
        assert session.scalar(text(_ADVISORY_LOCKS)) == 0, {
            "after_roots": root_locks,
            "after_children": child_locks,
            "after_delete": session.execute(
                text(
                    "SELECT classid::bigint,objid::bigint,objsubid FROM pg_locks "
                    "WHERE locktype='advisory' AND pid=pg_backend_pid()"
                )
            ).all(),
            "project_lock": session.scalar(
                text("SELECT hashtextextended(CAST(:p AS text),1963)"), {"p": f.project}
            ),
        }
        session.rollback()


def test_writes_to_a_source_with_saved_history_still_serialize_with_it(
    owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        document = Document(
            project_id=f.project, tenant_id=f.tenant, title="Saved", source_path="saved.txt"
        )
        session.add(document)
        session.flush()
        create_version(session, "document", document.id, {"text": "Saved"}, tenant_id=f.tenant)
        session.commit()
        document_id = document.id
    with Session(owner_engine) as session:
        session.add_all(
            [
                DocumentChunk(
                    document_id=document_id,
                    tenant_id=f.tenant,
                    chunk_index=number,
                    content=f"Chunk {number}",
                )
                for number in range(_ROWS)
            ]
        )
        session.flush()
        assert session.scalar(text(_ADVISORY_LOCKS)) == 1
        session.rollback()
