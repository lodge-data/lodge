"""Agent tool contract tests for search_project_assets."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.agent.search_tool import SearchProjectAssetsTool
from backend.core.auth.base import AuthUser
from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project

pytestmark = pytest.mark.unit


@pytest.fixture()
def tool(db_session: Session, project: Project, admin_user: User, session_factory):
    return SearchProjectAssetsTool(
        session_factory,
        project.id,
        admin_user.id,
        tenant_id=project.tenant_id,
        conversation_id=uuid.uuid4(),
        embedder=None,
        vectors=None,
        auth_user=AuthUser(
            user_id=str(admin_user.id),
            email=admin_user.email,
            display_name=admin_user.display_name or "Admin",
            is_admin=True,
            tenant_id=project.tenant_id,
        ),
    )


class TestSearchProjectAssetsTool:
    def test_schema_contract(self, tool: SearchProjectAssetsTool) -> None:
        assert tool.name() == "search_project_assets"
        assert tool.is_read_only()
        assert tool.requires_source_refs()
        schema = tool.schema()
        assert schema["parameters"]["required"] == ["query"]
        assert "offset" in schema["parameters"]["properties"]
        assert tool.paged_collections()["results"].offset_param == "offset"

    @pytest.mark.usefixtures("acting_admin")
    async def test_executes_without_embedder_and_records_exploration(
        self,
        tool: SearchProjectAssetsTool,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = Document(
            project_id=project.id,
            title="Emissions defeat device memo",
            source_path="memo.txt",
            tenant_id=project.tenant_id,
        )
        db_session.add(doc)
        db_session.commit()

        result = await tool.execute({"query": "defeat device memo", "top_k": 5})
        assert "error" not in result
        assert result["total"] >= 1
        top = result["results"][0]
        assert top["source_refs"], "hits must carry source refs for provenance"
        assert result["frontier_size"] >= result["total"]
        assert result["exploration_record_id"], "search must persist its exploration"

    async def test_empty_query_errors(self, tool: SearchProjectAssetsTool) -> None:
        result = await tool.execute({"query": "  "})
        assert result == {"error": "query is required"}

    @pytest.mark.usefixtures("acting_admin")
    async def test_ranked_results_support_stable_offset_pages(
        self,
        tool: SearchProjectAssetsTool,
        db_session: Session,
        project: Project,
    ) -> None:
        db_session.add_all(
            [
                Document(
                    project_id=project.id,
                    title=f"Wisconsin staffing packet {index}",
                    source_path=f"packet-{index}.txt",
                    tenant_id=project.tenant_id,
                )
                for index in range(3)
            ]
        )
        db_session.commit()

        first = await tool.execute({"query": "Wisconsin staffing packet", "top_k": 1})
        second = await tool.execute({"query": "Wisconsin staffing packet", "top_k": 1, "offset": 1})

        assert first["offset"] == 0
        assert first["next_offset"] == 1
        assert second["offset"] == 1
        assert first["results"][0]["asset_id"] != second["results"][0]["asset_id"]


class _LoopRecordingVectors:
    """Fake per-collection store that records which loop ran the search."""

    def __init__(self) -> None:
        self.loops: list[object] = []

    async def ensure_collection(self, name: str, dimension: int) -> None:
        return None

    async def search_in_collection(self, *args, **kwargs) -> list:
        import asyncio

        self.loops.append(asyncio.get_running_loop())
        return []


class _FakeEmbedder:
    async def embed_query(self, query: str) -> list[float]:
        return [0.0]

    def dimension(self) -> int:
        return 1


class TestVectorSearchLoopAffinity:
    async def test_vector_searches_run_on_the_calling_event_loop(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
        session_factory,
    ) -> None:
        """The shared pgvector pool is bound to the request loop; the tool
        must never run collection searches from a different loop (that
        corrupts pooled connections for every other tool)."""
        import asyncio

        vectors = _LoopRecordingVectors()
        tool = SearchProjectAssetsTool(
            session_factory,
            project.id,
            admin_user.id,
            tenant_id=project.tenant_id,
            conversation_id=uuid.uuid4(),
            embedder=_FakeEmbedder(),
            vectors=vectors,
            auth_user=AuthUser(
                user_id=str(admin_user.id),
                email=admin_user.email,
                display_name=admin_user.display_name or "Admin",
                is_admin=True,
                tenant_id=project.tenant_id,
            ),
        )
        doc = Document(
            project_id=project.id,
            title="Loop affinity probe",
            source_path="probe.txt",
            tenant_id=project.tenant_id,
        )
        db_session.add(doc)
        db_session.commit()

        calling_loop = asyncio.get_running_loop()
        result = await tool.execute({"query": "loop affinity probe"})
        assert "error" not in result
        assert vectors.loops, "vector collections should have been searched"
        assert all(loop is calling_loop for loop in vectors.loops)
