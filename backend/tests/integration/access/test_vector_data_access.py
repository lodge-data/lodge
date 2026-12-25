"""Source restrictions survive vector indexing, connection reuse and policy changes."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.vectors.base import VectorRecord
from backend.core.vectors.pgvector import PgVectorStore
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.modules.permissions.data_access.store import (
    intern_requirements,
    replace_principal_grants,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.isolated_reader_fixtures import engine as engine
from backend.tests.support.isolated_reader_fixtures import owner_engine as owner_engine
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_template as reader_database_template,
)
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_url as reader_database_url,
)
from backend.tests.support.test_database import RUNTIME_ROLE


@pytest.mark.asyncio
@pytest.mark.parametrize("access_fixture", [None, "legacy"], indirect=True)
async def test_vector_reads_are_policed_and_reused_connections_do_not_keep_identity(
    owner_engine: Engine, access_fixture: AccessFixture
) -> None:
    f = access_fixture
    source = uuid.uuid4()
    with Session(owner_engine) as session:
        document = Document(
            title="Source-backed vector",
            source_path="source.txt",
            mime_type="text/plain",
            project_id=f.project,
            tenant_id=f.tenant,
        )
        session.add(document)
        session.flush()
        document_id = document.id
        requirement = AccessRequirements(
            frozenset({ScopeRequirement(f.dimension, frozenset({f.first}))})
        )
        tuple_id = intern_requirements(session, f.project, requirement)
        session.execute(
            text("UPDATE documents SET own_access_tuple_id = :tuple WHERE id = :id"),
            {"tuple": tuple_id, "id": document_id},
        )
        session.commit()
    owner_url = owner_engine.url.set(drivername="postgresql")
    owner = PgVectorStore(owner_url.render_as_string(hide_password=False), min_size=1, max_size=1)
    runtime_url = owner_url.update_query_dict({"role": RUNTIME_ROLE})
    reader = PgVectorStore(
        runtime_url.render_as_string(hide_password=False), min_size=1, max_size=1
    )
    try:
        await owner.ensure_collection("document_embeddings", 3)
        await owner.upsert(
            [
                VectorRecord(
                    id=str(uuid.uuid4()),
                    embedding=[1.0, 0.0, 0.0],
                    content="Restricted source content",
                    metadata={"project_id": str(f.project), "document_id": str(document_id)},
                )
            ]
        )

        async def search(project_id=f.project):
            return await reader.search_in_collection(
                "document_embeddings",
                [1.0, 0.0, 0.0],
                filter_metadata={"project_id": str(project_id)},
            )

        with tenant_scope(f.tenant), principal_scope(f.principal):
            assert await search() == []
            pool = await reader._get_pool()
            async with pool.acquire() as connection:
                assert (
                    await connection.fetch(
                        "SELECT * FROM lodge_vector_candidate_ids("
                        "$1, $2::vector, $3::jsonb, $4, $5)",
                        "document_embeddings",
                        "[1,0,0]",
                        '{"project_id":"' + str(f.project) + '"}',
                        ["main"],
                        10,
                    )
                    == []
                )
        with Session(owner_engine) as session:
            replace_principal_grants(
                session,
                f.project,
                f.principal,
                source_kind="direct",
                source_id=source,
                key_ids=[f.first],
            )
            session.commit()
        with tenant_scope(f.tenant), principal_scope(f.principal):
            records = await search()
            assert [record.content for record in records] == ["Restricted source content"]
        # A source policy change must immediately protect already-indexed text.
        with Session(owner_engine) as session:
            stricter = intern_requirements(
                session,
                f.project,
                AccessRequirements(
                    frozenset({ScopeRequirement(f.dimension, frozenset({f.second}))})
                ),
            )
            session.execute(
                text("UPDATE documents SET own_access_tuple_id = :tuple WHERE id = :id"),
                {"tuple": stricter, "id": document_id},
            )
            session.commit()
        with tenant_scope(f.tenant), principal_scope(f.principal):
            assert await search() == []
        with Session(owner_engine) as session:
            session.execute(
                text("UPDATE documents SET own_access_tuple_id = :tuple WHERE id = :id"),
                {"tuple": tuple_id, "id": document_id},
            )
            session.commit()
        with tenant_scope(f.tenant), principal_scope(f.principal):
            assert len(await search()) == 1
        with tenant_scope(f.tenant), principal_scope(None):
            assert await search() == []
        with tenant_scope(uuid.uuid4()), principal_scope(f.principal):
            assert len(await search()) == (1 if f.tenant is None else 0)
        with Session(owner_engine) as session:
            replace_principal_grants(
                session, f.project, f.principal, source_kind="direct", source_id=source
            )
            session.commit()
        with tenant_scope(f.tenant), principal_scope(f.principal):
            assert await search() == []
        with Session(owner_engine) as session:
            session.execute(
                text("UPDATE documents SET own_access_tuple_id = NULL WHERE id = :id"),
                {"id": document_id},
            )
            session.commit()
        with tenant_scope(None), principal_scope(None):
            assert await search() == []
        with tenant_scope(uuid.uuid4()), principal_scope(None):
            assert await search() == []
        with tenant_scope(None), principal_scope(f.principal):
            assert len(await search()) == 1
        with tenant_scope(uuid.uuid4()), principal_scope(f.principal):
            assert len(await search()) == (1 if f.tenant is None else 0)
        with Session(owner_engine) as session:
            session.execute(
                text("UPDATE documents SET project_id = NULL WHERE id = :id"),
                {"id": document_id},
            )
            session.commit()
        with tenant_scope(f.tenant), principal_scope(f.principal):
            assert await search() == []
        with Session(owner_engine) as session:
            assert (
                session.scalar(
                    text("SELECT content FROM document_embeddings WHERE access_source_id = :id"),
                    {"id": document_id},
                )
                == "Restricted source content"
            )
        with Session(owner_engine) as session:
            session.execute(
                text("UPDATE documents SET project_id = :project WHERE id = :id"),
                {"project": f.project, "id": document_id},
            )
            session.commit()
        with tenant_scope(f.tenant), principal_scope(f.principal):
            assert len(await search()) == 1
        with Session(owner_engine) as session:
            destination = Project(
                name="Moved vector source",
                owner_id=uuid.UUID(f.principal.principal_id),
                tenant_id=f.tenant,
            )
            session.add(destination)
            session.flush()
            destination_id = destination.id
            session.execute(
                text("UPDATE documents SET project_id = :project WHERE id = :id"),
                {"project": destination_id, "id": document_id},
            )
            session.commit()
        try:
            with tenant_scope(f.tenant), principal_scope(f.principal):
                assert await search() == []
                assert len(await search(destination_id)) == 1
            with Session(owner_engine) as session:
                session.execute(text("DELETE FROM documents WHERE id = :id"), {"id": document_id})
                session.commit()
            with tenant_scope(f.tenant), principal_scope(f.principal):
                assert await search(destination_id) == []
        finally:
            with owner_engine.begin() as connection:
                connection.execute(
                    text("DELETE FROM projects WHERE id = :id"), {"id": destination_id}
                )
    finally:
        await reader.close()
        await owner.close()
