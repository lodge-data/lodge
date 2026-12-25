"""Regression coverage for governed agent entity commits."""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

from backend.tests.unit.ontology.resolution_tools_helpers import *  # noqa: F403


@pytest.mark.asyncio
async def test_semantic_resolution_agent_defers_to_contract_instead_of_direct_merge(
    db_session: Session,
    session_factory,
    monkeypatch: pytest.MonkeyPatch,
    project: Project,
) -> None:
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Interview",
        source_path="interview.txt",
    )
    chunk_id = uuid.uuid4()
    existing = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Ada Lovelace",
        aliases=["Ada Lovelace"],
        properties={},
    )
    db_session.add_all(
        [
            document,
            DocumentChunk(
                id=chunk_id,
                tenant_id=project.tenant_id,
                document_id=document.id,
                chunk_index=0,
                content="A. Lovelace described the machine.",
            ),
            existing,
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="person",
                display_name="Person",
            ),
            EntityResolutionContract(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type_name="person",
                hard_identifier_namespaces=["orcid"],
                weak_identifier_namespaces=[],
            ),
        ]
    )
    db_session.commit()

    async def fake_extract_entities_from_chunk(**_kwargs):
        return {
            "entities": [
                {
                    "name": "A. Lovelace",
                    "type": "person",
                    "properties": {"role": "mathematician"},
                    "context": "A. Lovelace described the machine.",
                }
            ]
        }

    async def fake_search_candidates(*_args, **_kwargs):
        return []

    async def fake_resolve_with_candidates(*_args, **_kwargs):
        return str(existing.id)

    async def fake_embed_entity(*_args, **_kwargs):
        return None

    class FakeVectors:
        async def ensure_collection(self, *_args, **_kwargs):
            return None

    class FakeEmbedder:
        def dimension(self) -> int:
            return 3

    monkeypatch.setattr(
        semantic_corpus,
        "extract_entities_from_chunk",
        fake_extract_entities_from_chunk,
    )
    monkeypatch.setattr(semantic_corpus, "_search_entity_candidates", fake_search_candidates)
    monkeypatch.setattr(semantic_corpus, "resolve_with_candidates", fake_resolve_with_candidates)
    monkeypatch.setattr(semantic_corpus, "_embed_entity", fake_embed_entity)

    totals = await semantic_corpus.process_corpus_semantic(
        client=object(),
        model="test-model",
        embedder=FakeEmbedder(),
        vectors=FakeVectors(),
        session_factory=session_factory,
        project_id=project.id,
        chunks=[
            {
                "chunk_id": str(chunk_id),
                "content": "A. Lovelace described the machine.",
                "document_title": "Interview",
                "document_id": str(document.id),
            }
        ],
    )

    assert totals["created"] == 1
    assert totals["merged"] == 0
    assert db_session.scalars(select(EntityResolutionDecision)).all() == []
    projection_run = db_session.scalars(
        select(OntologyProjectionRun).order_by(col(OntologyProjectionRun.started_at).desc())
    ).first()
    assert projection_run is not None
    assert projection_run.status == "completed"
    attempts = projection_run.stage_statuses["entity_resolution"]["details"]["attempts"]
    assert attempts[0]["candidate_entity_id"] == str(existing.id)
    assert attempts[0]["decision_status"] == "deferred_to_contract"


@pytest.mark.asyncio
async def test_semantic_resolution_agent_defers_direct_live_sql_candidates_to_contract(
    db_session: Session,
    session_factory,
    monkeypatch: pytest.MonkeyPatch,
    project: Project,
) -> None:
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Plea agreement",
        source_path="plea.txt",
    )
    chunk_id = uuid.uuid4()
    existing = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Robert Bosch LLC",
        aliases=["Robert Bosch LLC"],
        properties={},
    )
    db_session.add_all(
        [
            document,
            DocumentChunk(
                id=chunk_id,
                tenant_id=project.tenant_id,
                document_id=document.id,
                chunk_index=0,
                content="Robert Bosch, LLC appeared as a defendant.",
            ),
            existing,
            EntityResolutionContract(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type_name="organization",
                hard_identifier_namespaces=["ror_id"],
                weak_identifier_namespaces=[],
            ),
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="organization",
                display_name="Organization",
            ),
        ]
    )
    db_session.commit()

    async def fake_extract_entities_from_chunk(**_kwargs):
        return {
            "entities": [
                {
                    "name": "Robert Bosch, LLC",
                    "type": "organization",
                    "properties": {"role": "defendant"},
                    "context": "Robert Bosch, LLC appeared as a defendant.",
                }
            ]
        }

    async def fake_search_candidates(*_args, **_kwargs):
        return []

    async def fake_resolve_with_candidates(*_args, **kwargs):
        candidates = _args[3] if len(_args) > 3 else kwargs["candidates"]
        assert candidates[0]["entity_id"] == str(existing.id)
        assert candidates[0]["score"] == 1.0
        return str(existing.id)

    async def fake_embed_entity(*_args, **_kwargs):
        return None

    class FakeVectors:
        async def ensure_collection(self, *_args, **_kwargs):
            return None

        async def delete(self, *_args, **_kwargs):
            return None

    class FakeEmbedder:
        def dimension(self) -> int:
            return 3

    monkeypatch.setattr(
        semantic_corpus,
        "extract_entities_from_chunk",
        fake_extract_entities_from_chunk,
    )
    monkeypatch.setattr(semantic_corpus, "_search_entity_candidates", fake_search_candidates)
    monkeypatch.setattr(semantic_corpus, "resolve_with_candidates", fake_resolve_with_candidates)
    monkeypatch.setattr(semantic_corpus, "_embed_entity", fake_embed_entity)

    totals = await semantic_corpus.process_corpus_semantic(
        client=object(),
        model="test-model",
        embedder=FakeEmbedder(),
        vectors=FakeVectors(),
        session_factory=session_factory,
        project_id=project.id,
        chunks=[
            {
                "chunk_id": str(chunk_id),
                "content": "Robert Bosch, LLC appeared as a defendant.",
                "document_title": "Plea agreement",
                "document_id": str(document.id),
            }
        ],
    )

    assert totals["created"] == 1
    assert totals["merged"] == 0
    assert db_session.scalars(select(EntityResolutionDecision)).all() == []
    projection_run = db_session.scalars(
        select(OntologyProjectionRun).order_by(col(OntologyProjectionRun.started_at).desc())
    ).first()
    assert projection_run is not None
    attempts = projection_run.stage_statuses["entity_resolution"]["details"]["attempts"]
    assert attempts[0]["candidate_entity_id"] == str(existing.id)
    assert attempts[0]["decision_status"] == "deferred_to_contract"
    assert attempts[0]["outcome"] == "created_for_contract_resolution"
