"""Regression coverage for governed agent entity commits."""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

from backend.tests.unit.ontology.resolution_tools_helpers import *  # noqa: F403


def test_commit_entity_llm_merge_defers_to_contract_instead_of_direct_merge(
    db_session: Session,
    session_factory,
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

    tool = CommitEntityTool(
        session_factory,
        embedder=object(),
        vectors=object(),
        project_id=project.id,
        run_id=None,
    )
    result = tool._execute_sync(
        {
            "action": "merge",
            "name": "A. Lovelace",
            "type": "person",
            "document_id": str(document.id),
            "chunk_id": str(chunk_id),
            "merge_with_id": str(existing.id),
            "confidence": 0.81,
            "reasoning": "same mathematician",
        }
    )

    assert result["status"] == "created"
    assert result["entity_id"] != str(existing.id)
    assert result["resolution"]["candidate_entity_id"] == str(existing.id)
    assert result["resolution"]["decision_status"] == "deferred_to_contract"
    assert db_session.scalars(select(EntityResolutionDecision)).all() == []
    projection_run = db_session.scalars(
        select(OntologyProjectionRun).order_by(col(OntologyProjectionRun.started_at).desc())
    ).first()
    assert projection_run is not None
    assert projection_run.status == "completed"
    assert projection_run.source_locator == {"chunk_id": str(chunk_id)}
    assert projection_run.stage_statuses["entity_resolution"]["status"] == "completed"
    source_contribution = db_session.scalars(select(OntologyEntityContribution)).one()
    assert source_contribution.evidence_locator == {"chunk_id": str(chunk_id)}
    document_contribution = db_session.scalars(select(EntityDocumentContribution)).one()
    assert document_contribution.source_locator == {"chunk_id": str(chunk_id)}
    property_provenance = db_session.scalars(
        select(OntologyPropertyProvenance).where(
            col(OntologyPropertyProvenance.property_name) == "canonical_name"
        )
    ).one()
    assert property_provenance.source_locator == {"chunk_id": str(chunk_id)}
    assert property_provenance.document_chunk_id == chunk_id


def test_commit_entity_create_with_exact_match_defers_to_contract_path(
    db_session: Session,
    session_factory,
    project: Project,
) -> None:
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Court filing",
        source_path="filing.txt",
    )
    chunk_id = _add_document_chunk(
        db_session,
        project=project,
        document=document,
        content="Robert Bosch, LLC appeared in the filing.",
    )
    existing = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Robert Bosch LLC",
        aliases=["Robert Bosch LLC"],
        properties={},
    )
    db_session.add_all([document, existing])
    db_session.commit()

    tool = CommitEntityTool(
        session_factory,
        embedder=object(),
        vectors=object(),
        project_id=project.id,
        run_id=None,
    )
    result = tool._execute_sync(
        {
            "action": "create",
            "name": "Robert Bosch, LLC",
            "type": "organization",
            "document_id": str(document.id),
            "chunk_id": str(chunk_id),
            "confidence": 1.0,
            "reasoning": "Registry match found.",
        }
    )

    assert result["status"] == "created"
    assert result["entity_id"] != str(existing.id)
    assert result["resolution"]["candidate_entity_id"] == str(existing.id)
    assert result["resolution"]["decision_status"] == "deferred_to_contract"
    assert db_session.scalars(select(EntityResolutionDecision)).all() == []
    live_bosch_rows = db_session.scalars(
        select(Entity)
        .where(col(Entity.project_id) == project.id)
        .where(col(Entity.entity_type) == "organization")
        .where(col(Entity.archived_at).is_(None))
        .order_by(col(Entity.canonical_name), col(Entity.id))
    ).all()
    assert [entity.canonical_name for entity in live_bosch_rows] == [
        "Robert Bosch LLC",
        "Robert Bosch, LLC",
    ]


def test_commit_entity_create_with_single_conservative_variant_defers_to_contract_path(
    db_session: Session,
    session_factory,
    project: Project,
) -> None:
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Court filing",
        source_path="filing.txt",
    )
    chunk_id = _add_document_chunk(
        db_session,
        project=project,
        document=document,
        content="Ridgeline Group of America Finance, LLC appeared in the filing.",
    )
    existing = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Ridgeline Group of America Finance",
        aliases=["Ridgeline Group of America Finance"],
        properties={},
    )
    db_session.add_all([document, existing])
    db_session.commit()

    tool = CommitEntityTool(
        session_factory,
        embedder=object(),
        vectors=object(),
        project_id=project.id,
        run_id=None,
    )
    result = tool._execute_sync(
        {
            "action": "create",
            "name": "Ridgeline Group of America Finance, LLC",
            "type": "organization",
            "document_id": str(document.id),
            "chunk_id": str(chunk_id),
            "confidence": 1.0,
            "reasoning": "Registry variant found.",
        }
    )

    assert result["status"] == "created"
    assert result["entity_id"] != str(existing.id)
    assert result["resolution"]["candidate_entity_id"] == str(existing.id)
    assert result["resolution"]["decision_status"] == "deferred_to_contract"
    assert db_session.scalars(select(EntityResolutionDecision)).all() == []
    live_entities = db_session.scalars(
        select(Entity)
        .where(col(Entity.project_id) == project.id)
        .where(col(Entity.entity_type) == "organization")
        .where(col(Entity.archived_at).is_(None))
        .order_by(col(Entity.canonical_name), col(Entity.id))
    ).all()
    assert [entity.canonical_name for entity in live_entities] == [
        "Ridgeline Group of America Finance",
        "Ridgeline Group of America Finance, LLC",
    ]


def test_commit_entity_create_does_not_collapse_short_legal_suffixes(
    db_session: Session,
    session_factory,
    project: Project,
) -> None:
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Court filing",
        source_path="filing.txt",
    )
    chunk_id = _add_document_chunk(
        db_session,
        project=project,
        document=document,
        content="Robert Bosch LLC appeared in the filing.",
    )
    existing = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Robert Bosch GmbH",
        aliases=["Robert Bosch GmbH"],
        properties={},
    )
    db_session.add_all([document, existing])
    db_session.commit()

    tool = CommitEntityTool(
        session_factory,
        embedder=object(),
        vectors=object(),
        project_id=project.id,
        run_id=None,
    )
    result = tool._execute_sync(
        {
            "action": "create",
            "name": "Robert Bosch LLC",
            "type": "organization",
            "document_id": str(document.id),
            "chunk_id": str(chunk_id),
            "confidence": 1.0,
            "reasoning": "Distinct legal entity.",
        }
    )

    assert result["status"] == "created"
    live_names = db_session.scalars(
        select(Entity.canonical_name)
        .where(col(Entity.project_id) == project.id)
        .where(col(Entity.entity_type) == "organization")
        .where(col(Entity.archived_at).is_(None))
        .order_by(col(Entity.canonical_name))
    ).all()
    assert live_names == ["Robert Bosch GmbH", "Robert Bosch LLC"]


@pytest.mark.asyncio
async def test_commit_entity_create_with_semantic_candidate_defers_to_contract_path(
    db_session: Session,
    session_factory,
    project: Project,
) -> None:
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Court filing",
        source_path="filing.txt",
    )
    chunk_id = _add_document_chunk(
        db_session,
        project=project,
        document=document,
        content="RL Credit is described as Ridgeline's financing arm.",
    )
    existing = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Ridgeline Credit Inc.",
        aliases=["Ridgeline Credit Inc."],
        properties={},
    )
    db_session.add_all([document, existing])
    db_session.commit()

    class FakeEmbedder:
        def dimension(self) -> int:
            return 3

        async def embed_query(self, query: str) -> list[float]:
            assert "RL Credit" in query
            assert "financing arm" in query
            return [0.1, 0.2, 0.3]

    class FakeVectors:
        async def ensure_collection(self, *_args, **_kwargs) -> None:
            return None

        async def search(self, *_args, **_kwargs) -> list[VectorSearchResult]:
            return [
                VectorSearchResult(
                    id=str(existing.id),
                    score=0.91,
                    metadata={
                        "project_id": str(project.id),
                        "entity_type": "organization",
                        "canonical_name": existing.canonical_name,
                    },
                    content="Name: Ridgeline Credit Inc.",
                )
            ]

        async def delete(self, *_args, **_kwargs) -> int:
            return 0

    tool = CommitEntityTool(
        session_factory,
        embedder=FakeEmbedder(),
        vectors=FakeVectors(),
        project_id=project.id,
        run_id=None,
    )
    result = tool._execute_sync(
        {
            "action": "create",
            "name": "RL Credit",
            "type": "organization",
            "document_id": str(document.id),
            "chunk_id": str(chunk_id),
            "context": "RL Credit is described as Ridgeline's financing arm.",
            "confidence": 0.86,
            "reasoning": "Short form found in text.",
            "_commit_semantic_candidates": [
                {
                    "entity_id": str(existing.id),
                    "score": 0.91,
                    "metadata": {
                        "project_id": str(project.id),
                        "entity_type": "organization",
                        "canonical_name": existing.canonical_name,
                    },
                    "content": "Name: Ridgeline Credit Inc.",
                }
            ],
        }
    )

    assert result["status"] == "created"
    assert result["entity_id"] != str(existing.id)
    assert result["resolution"]["candidate_entity_id"] == str(existing.id)
    assert result["resolution"]["candidates"][0]["source"] == "semantic_commit"
    assert result["resolution"]["decision_status"] == "deferred_to_contract"
    assert db_session.scalars(select(EntityResolutionDecision)).all() == []


def test_commit_entity_create_with_unique_person_surname_defers_to_contract_path(
    db_session: Session,
    session_factory,
    project: Project,
) -> None:
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Court filing",
        source_path="filing.txt",
    )
    chunk_id = _add_document_chunk(
        db_session,
        project=project,
        document=document,
        content="Judge Pierson entered the order.",
    )
    existing = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="W. Michel Pierson",
        aliases=["W. Michel Pierson"],
        properties={},
    )
    db_session.add_all([document, existing])
    db_session.commit()

    tool = CommitEntityTool(
        session_factory,
        embedder=object(),
        vectors=object(),
        project_id=project.id,
        run_id=None,
    )
    result = tool._execute_sync(
        {
            "action": "create",
            "name": "Pierson",
            "type": "person",
            "document_id": str(document.id),
            "chunk_id": str(chunk_id),
            "confidence": 1.0,
            "reasoning": "Judge Pierson refers to W. Michel Pierson.",
        }
    )

    assert result["status"] == "created"
    assert result["entity_id"] != str(existing.id)
    assert result["resolution"]["candidate_entity_id"] == str(existing.id)
    assert result["resolution"]["decision_status"] == "deferred_to_contract"
    assert db_session.scalars(select(EntityResolutionDecision)).all() == []
    live_people = db_session.scalars(
        select(Entity)
        .where(col(Entity.project_id) == project.id)
        .where(col(Entity.entity_type) == "person")
        .where(col(Entity.archived_at).is_(None))
        .order_by(col(Entity.canonical_name), col(Entity.id))
    ).all()
    assert [entity.canonical_name for entity in live_people] == ["Pierson", "W. Michel Pierson"]
