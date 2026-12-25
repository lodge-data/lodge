"""Regression coverage for governed agent entity commits."""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

from backend.tests.unit.ontology.resolution_tools_helpers import *  # noqa: F403


def test_commit_entity_rejects_unsafe_single_token_merge(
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
        content="Bosch appeared in the filing.",
    )
    ridgeline = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Ridgeline AG",
        aliases=["Ridgeline AG"],
        properties={},
    )
    db_session.add_all([document, ridgeline])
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
            "name": "Bosch",
            "type": "organization",
            "document_id": str(document.id),
            "chunk_id": str(chunk_id),
            "merge_with_id": str(ridgeline.id),
            "confidence": 1.0,
            "reasoning": "Incorrect context-only match.",
        }
    )

    assert result["error"].startswith("Unsafe merge")
    db_session.refresh(ridgeline)
    assert ridgeline.aliases == ["Ridgeline AG"]
    assert db_session.scalars(select(OntologyProjectionRun)).all() == []


def test_commit_entity_rejects_cross_type_merge_before_graph_writes(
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
        content="Notice of Appeal appeared in the filing.",
    )
    filing = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="court_filing",
        canonical_name="Notice of Appeal",
        aliases=["Notice of Appeal"],
        properties={},
    )
    db_session.add_all([document, filing])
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
            "name": "Notice of Appeal",
            "type": "court_case",
            "document_id": str(document.id),
            "chunk_id": str(chunk_id),
            "merge_with_id": str(filing.id),
            "confidence": 1.0,
            "reasoning": "Incorrect cross-type match.",
        }
    )

    assert "but extracted entity" in result["error"]
    assert db_session.scalars(select(EntityResolutionDecision)).all() == []
    assert db_session.scalars(select(OntologyProjectionRun)).all() == []


def test_commit_entity_rejects_types_outside_source_contract_scope(
    db_session: Session,
    session_factory,
    project: Project,
) -> None:
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Parish homepage",
        source_path="parish.html",
    )
    chunk_id = _add_document_chunk(
        db_session,
        project=project,
        document=document,
        content="Saint Mary Parish lists Father Ansel as pastor.",
    )
    db_session.add(document)
    db_session.commit()

    tool = CommitEntityTool(
        session_factory,
        embedder=object(),
        vectors=object(),
        project_id=project.id,
        run_id=None,
        allowed_entity_types=("church",),
    )
    result = tool._execute_sync(
        {
            "action": "create",
            "name": "Father Ansel",
            "type": "priest",
            "document_id": str(document.id),
            "chunk_id": str(chunk_id),
            "confidence": 1.0,
            "reasoning": "Listed as pastor.",
        }
    )

    assert result == {
        "error": "entity type 'priest' is not allowed by this source ontology contract"
    }
    assert db_session.scalars(select(OntologyProjectionRun)).all() == []
