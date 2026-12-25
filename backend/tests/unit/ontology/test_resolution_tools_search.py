"""Regression coverage for governed agent entity commits."""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

from backend.tests.unit.ontology.resolution_tools_helpers import *  # noqa: F403


@pytest.mark.asyncio
async def test_search_registry_tool_returns_error_for_missing_query(project: Project) -> None:
    class FakeEmbedder:
        def dimension(self) -> int:
            raise AssertionError("dimension should not be read for invalid input")

        async def embed_query(self, _query: str) -> list[float]:
            raise AssertionError("embed_query should not be called for invalid input")

    class FakeVectors:
        async def ensure_collection(self, *_args, **_kwargs) -> None:
            raise AssertionError("collection setup should not run for invalid input")

        async def search(self, *_args, **_kwargs) -> list[object]:
            raise AssertionError("search should not be called for invalid input")

    tool = SearchRegistryTool(
        embedder=FakeEmbedder(),
        vectors=FakeVectors(),
        project_id=project.id,
        tenant_id=project.tenant_id,
    )

    result = await tool.execute({})

    assert result == {"error": "query is required"}


@pytest.mark.asyncio
async def test_search_registry_tool_includes_exact_live_sql_match_before_vectors(
    db_session: Session,
    session_factory,
    project: Project,
) -> None:
    existing = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Robert Bosch LLC",
        aliases=["Robert Bosch LLC"],
        properties={},
    )
    db_session.add(existing)
    db_session.commit()

    class FakeEmbedder:
        def dimension(self) -> int:
            return 3

        async def embed_query(self, query: str) -> list[float]:
            assert query == "Robert Bosch, LLC"
            return [0.1, 0.2, 0.3]

    class FakeVectors:
        async def ensure_collection(self, *_args, **_kwargs) -> None:
            return None

        async def search(self, *_args, **_kwargs) -> list[VectorSearchResult]:
            return []

        async def delete(self, *_args, **_kwargs) -> None:
            return None

    tool = SearchRegistryTool(
        embedder=FakeEmbedder(),
        vectors=FakeVectors(),
        project_id=project.id,
        session_factory=session_factory,
        tenant_id=project.tenant_id,
    )

    result = await tool.execute(
        {"query": "Robert Bosch, LLC", "entity_type": "organization", "top_k": 5}
    )

    assert result["matches"][0]["entity_id"] == str(existing.id)
    assert result["matches"][0]["score"] == 1.0
    assert result["matches"][0]["name"] == "Robert Bosch LLC"


@pytest.mark.asyncio
async def test_search_registry_tool_includes_conservative_name_variants(
    db_session: Session,
    session_factory,
    project: Project,
) -> None:
    court = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="United States District Court, Northern District of California",
        aliases=["United States District Court, Northern District of California"],
        properties={},
    )
    case = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="court_case",
        canonical_name=(
            "In re: Ridgeline ‘Clean Engine’ Marketing, Sales Practices, "
            "and Products Liability Litigation"
        ),
        aliases=[],
        properties={},
    )
    db_session.add_all([court, case])
    db_session.commit()

    class FakeEmbedder:
        def dimension(self) -> int:
            return 3

        async def embed_query(self, _query: str) -> list[float]:
            return [0.1, 0.2, 0.3]

    class FakeVectors:
        async def ensure_collection(self, *_args, **_kwargs) -> None:
            return None

        async def search(self, *_args, **_kwargs) -> list[VectorSearchResult]:
            return []

        async def delete(self, *_args, **_kwargs) -> None:
            return None

    tool = SearchRegistryTool(
        embedder=FakeEmbedder(),
        vectors=FakeVectors(),
        project_id=project.id,
        session_factory=session_factory,
        tenant_id=project.tenant_id,
    )

    court_result = await tool.execute(
        {
            "query": "United States District Court for the Northern District of California",
            "entity_type": "organization",
            "top_k": 5,
        }
    )
    case_result = await tool.execute(
        {
            "query": (
                "In re Ridgeline Clean Engine Marketing, Sales Practices, and Products Litigation"
            ),
            "entity_type": "court_case",
            "top_k": 5,
        }
    )

    assert court_result["matches"][0]["entity_id"] == str(court.id)
    assert 0.9 <= court_result["matches"][0]["score"] < 1.0
    assert case_result["matches"][0]["entity_id"] == str(case.id)
