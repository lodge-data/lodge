"""Holding document extraction for review: nothing reaches the graph until a
reviewer decides, and acceptance writes exactly the reviewed items."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from sqlmodel import Session, col, func, select

from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.models.knowledge.ontology_extraction_reviews import OntologyExtractionReview
from backend.models.knowledge.ontology_projection_policies import OntologyProjectionPolicy
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.projects.projects import Project
from backend.modules.asset_graph.assets import entities as entities_module
from backend.modules.asset_graph.assets.entities import (
    materialize_entities,
    register_entities_asset,
)
from backend.modules.asset_graph.core.registry import _clear_registry
from backend.modules.ontology.extraction_review.decisions import (
    EXTRACTION_REVIEW_ACCEPT_TRIGGER,
    ExtractionReviewConflictError,
    accept_extraction_review,
    pending_review_for_decision,
    reject_extraction_review,
)
from backend.modules.ontology.extraction_review.items import (
    UnknownReviewItemError,
    review_items,
)
from backend.modules.ontology.foundry.records import DocumentExtraction
from backend.tests.support.document_citation_fixtures import PagedDocument, make_paged_document
from backend.tests.unit.asset_entities.helpers import make_context
from backend.tests.unit.ontology.test_single_pass_page_citations import (
    JANE_CONTEXT,
    _extraction,
    _seed_ontology,
)

pytestmark = pytest.mark.unit

# Item keys of ``_extraction``: records o1 (Acme), p1 (Jane), o2 (Beacon) and
# the one relation p1 employed_by o1.
ACME, JANE, BEACON, JANE_AT_ACME = "e0", "e1", "e2", "r0"


@pytest.fixture(autouse=True)
def _entities_asset(session_factory, monkeypatch: pytest.MonkeyPatch):
    """The real ``entities`` asset and single-pass resolver, with the LLM call
    and the teacher-trace upload replaced by the canned extraction."""

    _clear_registry()
    register_entities_asset()
    entities_module._session_factory_override = session_factory
    extractions: dict[str, DocumentExtraction] = {}

    monkeypatch.setattr(
        "backend.modules.ontology.foundry.chunked_extractor.extract_document_chunked",
        lambda client, count_tokens, *, document_id, **kwargs: extractions[document_id],
    )
    monkeypatch.setattr("backend.core.llm.client.make_sync_chat_client", lambda agent: object())
    monkeypatch.setattr(
        "backend.core.llm.dispatch.get_active_agent",
        lambda session, **_: SimpleNamespace(base_url="http://llm.local", model="m", provider="p"),
    )
    monkeypatch.setattr(
        "backend.modules.asset_graph.assets.document_entity_resolver.validate_llm_base_url",
        lambda url, error_cls=RuntimeError: None,
    )
    monkeypatch.setattr(
        "backend.modules.ontology.vocabulary_resolution.project_type_embedding_context",
        lambda session, *, tenant_id, project_id: None,
    )
    monkeypatch.setattr(
        "backend.modules.ontology.foundry.teacher_trace_storage.persist_teacher_trace_artifact",
        lambda **kwargs: {"key": "trace.json", "sha256": "abc"},
    )
    yield extractions
    _clear_registry()
    entities_module._session_factory_override = None


def _paged(db_session: Session, project: Project) -> PagedDocument:
    _seed_ontology(db_session, project)
    paged = make_paged_document(db_session, project)
    db_session.add(
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="document",
            source_asset_id=paged.id,
            target_asset_key="entities",
            mode="immediate",
            metadata_json={
                "ontology_contract_mode": "entities_and_relationships",
                "entity_type_scope": "unbounded",
                "relationship_type_scope": "unbounded",
            },
        )
    )
    db_session.add(
        EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="*",
            strategy="deterministic_only",
        )
    )
    db_session.commit()
    return paged


def _extract(db_session: Session, extractions: dict, paged: PagedDocument) -> dict:
    extractions[str(paged.id)] = _extraction(paged.id)
    return materialize_entities(context=make_context(db_session, str(paged.id)))


def _set_mode(db_session: Session, project: Project, mode: str) -> None:
    project.extraction_review_mode = mode
    db_session.add(project)
    db_session.commit()


def _graph_counts(db_session: Session, project: Project) -> tuple[int, int, int, int]:
    def count(model: type) -> int:
        return int(
            db_session.exec(
                select(func.count()).select_from(model).where(col(model.project_id) == project.id)
            ).one()
        )

    return (
        count(Entity),
        count(EntityRelationship),
        count(OntologyEntityContribution),
        count(OntologyRelationshipContribution),
    )


def _reviews(db_session: Session, paged: PagedDocument) -> list[OntologyExtractionReview]:
    db_session.expire_all()
    return list(
        db_session.exec(
            select(OntologyExtractionReview)
            .where(col(OntologyExtractionReview.document_id) == paged.id)
            .order_by(col(OntologyExtractionReview.created_at))
        ).all()
    )


def test_mode_off_writes_extraction_as_before(
    db_session: Session, project: Project, _entities_asset
) -> None:
    paged = _paged(db_session, project)

    result = _extract(db_session, _entities_asset, paged)

    assert result["entities_created"] == 3
    assert "held" not in result
    assert _graph_counts(db_session, project) == (3, 1, 3, 1)
    assert _reviews(db_session, paged) == []


def test_hold_writes_nothing_and_stores_a_pending_review(
    db_session: Session, project: Project, _entities_asset
) -> None:
    paged = _paged(db_session, project)
    _extract(db_session, _entities_asset, paged)
    before = _graph_counts(db_session, project)
    _set_mode(db_session, project, "hold")

    result = _extract(db_session, _entities_asset, paged)

    # The re-extraction neither removes the accepted contribution nor adds one.
    assert _graph_counts(db_session, project) == before
    assert result["held"] is True
    assert result["entities_created"] == 0
    assert result["failed_batches"] == []
    [review] = _reviews(db_session, paged)
    assert review.status == "pending"
    assert (review.records_count, review.relations_count) == (3, 1)
    assert review.project_relationships is True
    assert review.extractor["model"] == "fake"
    assert "teacher_traces" not in review.extraction
    run = db_session.get(OntologyProjectionRun, uuid.UUID(result["projection_run_id"]))
    assert run is not None
    assert review.projection_run_id == run.id
    assert run.status == "blocked"
    assert run.stage_statuses["review_decisions"]["status"] == "needs_review"


def test_new_extraction_supersedes_the_pending_review(
    db_session: Session, project: Project, _entities_asset
) -> None:
    paged = _paged(db_session, project)
    _set_mode(db_session, project, "hold")

    _extract(db_session, _entities_asset, paged)
    _extract(db_session, _entities_asset, paged)

    assert [review.status for review in _reviews(db_session, paged)] == [
        "superseded",
        "pending",
    ]
    superseded = _reviews(db_session, paged)[0]
    with pytest.raises(ExtractionReviewConflictError):
        pending_review_for_decision(db_session, superseded.id)
    held_run = db_session.get(OntologyProjectionRun, superseded.projection_run_id)
    assert held_run is not None and held_run.status == "completed"


def test_direct_extraction_supersedes_a_pending_review(
    db_session: Session, project: Project, _entities_asset
) -> None:
    paged = _paged(db_session, project)
    _set_mode(db_session, project, "hold")
    _extract(db_session, _entities_asset, paged)
    _set_mode(db_session, project, "off")

    result = _extract(db_session, _entities_asset, paged)

    # The direct write is the newer extraction; the older held one can no
    # longer be accepted over it.
    assert result["entities_created"] == 3
    assert [review.status for review in _reviews(db_session, paged)] == ["superseded"]


def test_review_items_cite_quotes_by_page(
    db_session: Session, project: Project, _entities_asset
) -> None:
    from backend.modules.ontology.extraction_review.decisions import (
        evidence_locator_for_document,
    )

    paged = _paged(db_session, project)
    extraction = _extraction(paged.id)

    items = review_items(extraction, evidence_locator_for_document(db_session, paged.document))

    groups = {group["entity_type"]: group["items"] for group in items["entity_groups"]}
    assert [item["name"] for item in groups["organization"]] == ["Acme Corp", "Beacon LLC"]
    [jane] = groups["person"]
    assert jane["key"] == JANE
    assert jane["evidence"] == [{"quote": JANE_CONTEXT, "page_number": 2, "located": True}]
    [relation] = items["relations"]
    assert relation["key"] == JANE_AT_ACME
    assert relation["subject"] == {"key": JANE, "name": "Jane Roe"}
    assert relation["object"] == {"key": ACME, "name": "Acme Corp"}
    assert relation["evidence"][0]["page_number"] == 2


def test_accept_writes_only_reviewed_items_with_evidence(
    db_session: Session, project: Project, admin_user: User, _entities_asset
) -> None:
    paged = _paged(db_session, project)
    _set_mode(db_session, project, "hold")
    _extract(db_session, _entities_asset, paged)
    [held] = _reviews(db_session, paged)

    review = pending_review_for_decision(db_session, held.id)
    accept_extraction_review(
        db_session, review, actor_id=admin_user.id, exclude=[ACME], note="Acme is a typo"
    )
    db_session.commit()

    # Acme is excluded, and so is the relation that ends at it.
    names = set(
        db_session.exec(select(Entity.canonical_name).where(Entity.project_id == project.id))
    )
    assert names == {"Jane Roe", "Beacon LLC"}
    assert _graph_counts(db_session, project) == (2, 0, 2, 0)
    jane = db_session.exec(
        select(OntologyEntityContribution).where(
            col(OntologyEntityContribution.entity_name) == "Jane Roe"
        )
    ).one()
    assert jane.evidence_locator is not None
    assert jane.evidence_locator["page_number"] == 2
    assert jane.evidence_locator["chunk_id"] == str(paged.chunks[1].id)

    [decided] = _reviews(db_session, paged)
    assert decided.status == "partially_accepted"
    assert decided.decided_by == admin_user.id
    assert decided.decided_at is not None
    assert decided.decision_note == "Acme is a typo"
    assert decided.excluded == [ACME]
    assert decided.result is not None and decided.result["created"] == 2
    decision_run = db_session.get(
        OntologyProjectionRun, uuid.UUID(decided.result["decision_run_id"])
    )
    assert decision_run is not None
    assert decision_run.trigger_kind == EXTRACTION_REVIEW_ACCEPT_TRIGGER
    assert decision_run.actor_id == admin_user.id
    assert decision_run.status == "completed"
    assert jane.projection_run_id == decision_run.id
    held_run = db_session.get(OntologyProjectionRun, decided.projection_run_id)
    assert held_run is not None and held_run.status == "completed"
    assert (
        held_run.stage_statuses["review_decisions"]["details"]["decision"] == "partially_accepted"
    )

    with pytest.raises(ExtractionReviewConflictError):
        pending_review_for_decision(db_session, decided.id)


def test_accept_replaces_the_documents_previous_contribution(
    db_session: Session, project: Project, admin_user: User, _entities_asset
) -> None:
    paged = _paged(db_session, project)
    _extract(db_session, _entities_asset, paged)
    _set_mode(db_session, project, "hold")
    _extract(db_session, _entities_asset, paged)
    [held] = _reviews(db_session, paged)

    accept_extraction_review(
        db_session,
        pending_review_for_decision(db_session, held.id),
        actor_id=admin_user.id,
        exclude=[],
        note=None,
    )
    db_session.commit()

    contributions = db_session.exec(
        select(OntologyEntityContribution).where(
            col(OntologyEntityContribution.project_id) == project.id
        )
    ).all()
    assert sorted(row.entity_name for row in contributions) == [
        "Acme Corp",
        "Beacon LLC",
        "Jane Roe",
    ]
    assert _reviews(db_session, paged)[0].status == "accepted"


def test_accept_rejects_unknown_item_keys(
    db_session: Session, project: Project, admin_user: User, _entities_asset
) -> None:
    paged = _paged(db_session, project)
    _set_mode(db_session, project, "hold")
    _extract(db_session, _entities_asset, paged)
    [held] = _reviews(db_session, paged)

    with pytest.raises(UnknownReviewItemError):
        accept_extraction_review(
            db_session,
            pending_review_for_decision(db_session, held.id),
            actor_id=admin_user.id,
            exclude=["e99"],
            note=None,
        )


def test_reject_writes_nothing(
    db_session: Session, project: Project, admin_user: User, _entities_asset
) -> None:
    paged = _paged(db_session, project)
    _set_mode(db_session, project, "hold")
    _extract(db_session, _entities_asset, paged)
    [held] = _reviews(db_session, paged)

    reject_extraction_review(
        db_session,
        pending_review_for_decision(db_session, held.id),
        actor_id=admin_user.id,
        note="wrong document",
    )
    db_session.commit()

    assert _graph_counts(db_session, project) == (0, 0, 0, 0)
    [rejected] = _reviews(db_session, paged)
    assert rejected.status == "rejected"
    assert rejected.result is None
    with pytest.raises(ExtractionReviewConflictError):
        pending_review_for_decision(db_session, rejected.id)
