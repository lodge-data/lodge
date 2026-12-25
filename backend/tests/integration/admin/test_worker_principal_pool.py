"""A worker's retained run session cannot starve its tool authorization."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, text
from sqlmodel import Session

import backend.workers.runtime as runtime
from backend.config.workers import WorkerSettings
from backend.core.agent.authorized_tools import AuthorizedTool
from backend.core.agent.contracts import Tool
from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture


@pytest.mark.parametrize("actors", [1, 4])
def test_worker_run_can_authorize_and_execute_nested_reads(
    owner_engine, runtime_database_url, access_fixture: AccessFixture, monkeypatch, actors
):
    f = access_fixture
    with Session(owner_engine) as session:
        session.add(
            Entity(
                project_id=f.project,
                tenant_id=f.tenant,
                entity_type="record",
                canonical_name="Worker-visible record",
            )
        )
        session.commit()
    monkeypatch.setattr(
        runtime,
        "settings",
        SimpleNamespace(
            **WorkerSettings().model_dump(), database_url=runtime_database_url, debug=False
        ),
    )
    monkeypatch.setattr(runtime, "_engine", None)
    monkeypatch.setattr(
        "sqlmodel.create_engine",
        lambda *args, **kwargs: create_engine(*args, **kwargs, pool_timeout=1),
    )
    engine = runtime.get_engine()
    barrier = Barrier(actors)

    class ReadTool(Tool):
        def name(self):
            return "query_ontology"

        def schema(self):
            return {"name": self.name(), "parameters": {"type": "object", "properties": {}}}

        def is_read_only(self):
            return True

        async def execute(self, tool_input):
            with runtime.get_session() as session:
                return list(
                    session.execute(
                        text("SELECT canonical_name FROM entities WHERE project_id=:id"),
                        {"id": f.project},
                    ).scalars()
                )

    def run():
        with tenant_scope(f.tenant), principal_scope(f.principal), runtime.get_session() as outer:
            outer.execute(text("SELECT id FROM projects WHERE id=:id"), {"id": f.project})
            barrier.wait(timeout=10)
            tool = AuthorizedTool(
                ReadTool(),
                session_factory=runtime.get_session,
                project_id=f.project,
                caller=AuthUser(
                    user_id=f.principal.principal_id,
                    email="reader@example.test",
                    display_name="Reader",
                ),
            )
            return asyncio.run(tool.execute({}))

    try:
        with ThreadPoolExecutor(max_workers=actors) as executor:
            futures = [executor.submit(run) for _ in range(actors)]
            assert [future.result(timeout=15) for future in futures] == [
                ["Worker-visible record"]
            ] * actors
    finally:
        engine.dispose()
