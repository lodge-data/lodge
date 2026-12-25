"""Snapshot replay through the real document pipeline write path."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlmodel import Session, col, select

from backend.models.documents.documents import Document, DocumentChunk
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.projects.projects import Project
from backend.modules.ontology.foundry.datasets import (
    write_jsonl,
    write_snapshot_manifest,
)
from backend.scripts.ontology.ontology_corpus_replay_ingest import replay_snapshot

pytestmark = pytest.mark.usefixtures("acting_admin")


def _single_extraction_snapshot(tmp_path: Path, extraction: dict) -> Path:
    files = {
        "extractions.jsonl": write_jsonl(tmp_path / "extractions.jsonl", [extraction]),
        "coref_pairs.jsonl": write_jsonl(tmp_path / "coref_pairs.jsonl", []),
        "failures.jsonl": write_jsonl(tmp_path / "failures.jsonl", []),
    }
    write_snapshot_manifest(
        tmp_path, files=files, prompt_version="er-v1", provenance={"provider": "test"}
    )
    return tmp_path


def _snapshot(tmp_path: Path) -> Path:
    return _single_extraction_snapshot(
        tmp_path,
        {
            "document_id": "doc-replay-1",
            "extraction_state": "complete",
            "records": [
                {
                    "record_id": "r1",
                    "canonical_name": "Garrin Pattlow",
                    "entity_type": "person",
                    "aliases": ["Coach Patterson"],
                    "attributes": {"role": "head coach"},
                    "mentions": [
                        {"surface": "Garrin Pattlow", "context": "Garrin Pattlow coached TCU."}
                    ],
                    "salient_context": [],
                },
                {
                    "record_id": "r2",
                    "canonical_name": "TCU",
                    "entity_type": "sports_team",
                    "aliases": [],
                    "attributes": {},
                    "mentions": [{"surface": "TCU", "context": "TCU football program."}],
                    "salient_context": [],
                },
            ],
            "relations": [
                {
                    "subject_record_id": "r1",
                    "object_record_id": "r2",
                    "predicate": "became_head_coach_of",
                    "polarity": "asserted",
                    "evidence_context": "took over head coaching duties in 2000",
                },
                {
                    "subject_record_id": "r1",
                    "object_record_id": "r1",
                    "predicate": "self_loop",
                    "polarity": "asserted",
                },
            ],
        },
    )


def test_replay_drives_full_pipeline_write_path(
    db_session: Session, project: Project, tmp_path: Path
) -> None:
    snapshot = _snapshot(tmp_path)

    totals = replay_snapshot(
        db_session,
        snapshot_dir=snapshot,
        project=project,
        provenance_by_doc={
            "doc-replay-1": {"url": "https://example.com/gp", "title": "Patterson era"}
        },
    )

    assert totals == {
        "documents": 1,
        "skipped_existing": 0,
        "entities": 2,
        "relationships": 1,
        "records_skipped": 0,
        "relations_skipped": 1,
        "errors": 0,
    }
    document = db_session.exec(select(Document).where(col(Document.project_id) == project.id)).one()
    assert document.processing_status == "complete"
    assert document.extra_metadata["web_corpus_document_id"] == "doc-replay-1"
    chunks = db_session.exec(
        select(DocumentChunk).where(col(DocumentChunk.document_id) == document.id)
    ).all()
    assert len(chunks) == 1

    contributions = db_session.exec(
        select(OntologyEntityContribution).where(
            col(OntologyEntityContribution.project_id) == project.id
        )
    ).all()
    assert len(contributions) == 2
    assert all(c.canonical_entity_id is not None for c in contributions)

    entities = {
        e.canonical_name: e
        for e in db_session.exec(select(Entity).where(col(Entity.project_id) == project.id)).all()
    }
    assert set(entities) == {"Garrin Pattlow", "TCU"}
    assert entities["Garrin Pattlow"].properties["__source_url__"] == "https://example.com/gp"

    edge = db_session.exec(
        select(EntityRelationship).where(col(EntityRelationship.project_id) == project.id)
    ).one()
    assert edge.from_entity_id == entities["Garrin Pattlow"].id
    assert edge.to_entity_id == entities["TCU"].id
    # No governed vocabulary in this project: pure pass-through predicate.
    assert edge.relationship_type == "became_head_coach_of"
    # The write went through a projection envelope, not a bare insert.
    assert edge.projection_run_id is not None
    runs = db_session.exec(
        select(OntologyProjectionRun).where(col(OntologyProjectionRun.project_id) == project.id)
    ).all()
    assert {run.trigger_kind for run in runs} == {"web_corpus_snapshot_replay"}
    assert all(run.status == "completed" for run in runs)


def test_replay_is_idempotent_per_document(
    db_session: Session, project: Project, tmp_path: Path
) -> None:
    snapshot = _snapshot(tmp_path)
    replay_snapshot(db_session, snapshot_dir=snapshot, project=project)

    again = replay_snapshot(db_session, snapshot_dir=snapshot, project=project)

    assert again["documents"] == 0
    assert again["skipped_existing"] == 1


def _person_record(record_id: str, attributes: dict[str, str]) -> dict:
    return {
        "record_id": record_id,
        "canonical_name": "Zeno Tarrant",
        "entity_type": "person",
        "aliases": [],
        "attributes": attributes,
        "mentions": [{"surface": "Zeno Tarrant", "context": "Zeno Tarrant on the roster."}],
        "salient_context": [],
    }


def test_replay_consolidates_duplicate_person_records_in_one_document(
    db_session: Session, project: Project, tmp_path: Path
) -> None:
    # Roster pages list the same player twice (offense/defense depth charts);
    # both records collapse onto one contribution key, the second refresh
    # resets its status, and the re-projection must land on the same entity
    # instead of tripping the cross-document person merge guard.
    snapshot = _single_extraction_snapshot(
        tmp_path,
        {
            "document_id": "doc-dupe-person",
            "extraction_state": "complete",
            "records": [
                _person_record("r1", {"position": "QB"}),
                _person_record("r2", {"class_year": "JR"}),
            ],
            "relations": [],
        },
    )

    totals = replay_snapshot(db_session, snapshot_dir=snapshot, project=project)

    assert totals["errors"] == 0
    assert totals["documents"] == 1
    entities = db_session.exec(select(Entity).where(col(Entity.project_id) == project.id)).all()
    assert [entity.canonical_name for entity in entities] == ["Zeno Tarrant"]
    contributions = db_session.exec(
        select(OntologyEntityContribution).where(
            col(OntologyEntityContribution.project_id) == project.id
        )
    ).all()
    assert len(contributions) == 1
    assert contributions[0].canonical_entity_id == entities[0].id


def test_replay_skips_contract_violating_records_without_failing_document(
    db_session: Session, project: Project, tmp_path: Path
) -> None:
    # Extraction noise (a whole roster table captured as one record "name")
    # must not wedge the document or truncate into a fake entity; the good
    # records still ingest and the skip is counted.
    snapshot = _single_extraction_snapshot(
        tmp_path,
        {
            "document_id": "doc-noise-record",
            "extraction_state": "complete",
            "records": [
                _person_record("r1", {"position": "QB"}),
                {
                    "record_id": "r2",
                    "canonical_name": "Aj Dorkins Jr. DT, NG " * 30,
                    "entity_type": "document_fragment",
                    "aliases": [],
                    "attributes": {},
                    "mentions": [{"surface": "roster", "context": "roster table"}],
                    "salient_context": [],
                },
            ],
            "relations": [],
        },
    )

    totals = replay_snapshot(db_session, snapshot_dir=snapshot, project=project)

    assert totals["errors"] == 0
    assert totals["documents"] == 1
    assert totals["records_skipped"] == 1
    assert totals["entities"] == 1
    entities = db_session.exec(select(Entity).where(col(Entity.project_id) == project.id)).all()
    assert [entity.canonical_name for entity in entities] == ["Zeno Tarrant"]


def test_replay_strips_nul_characters_from_extraction_strings(
    db_session: Session, project: Project, tmp_path: Path
) -> None:
    snapshot = _single_extraction_snapshot(
        tmp_path,
        {
            "document_id": "doc-nul",
            "extraction_state": "complete",
            "records": [
                {
                    "record_id": "r1",
                    "canonical_name": "Garrin Pattlow",
                    "entity_type": "person",
                    "aliases": [],
                    "attributes": {"note": "stat\x00line"},
                    "mentions": [
                        {"surface": "Garrin Pattlow", "context": "Garrin\x00 Pattlow coached."}
                    ],
                    "salient_context": [],
                }
            ],
            "relations": [],
        },
    )

    totals = replay_snapshot(
        db_session,
        snapshot_dir=snapshot,
        project=project,
        provenance_by_doc={"doc-nul": {"url": "https://example.com/gp", "title": "Bad\x00Title"}},
    )

    assert totals["errors"] == 0
    assert totals["documents"] == 1
    document = db_session.exec(select(Document).where(col(Document.project_id) == project.id)).one()
    assert "\x00" not in document.title
    assert document.title == "BadTitle"
    chunk = db_session.exec(
        select(DocumentChunk).where(col(DocumentChunk.document_id) == document.id)
    ).one()
    assert "\x00" not in chunk.content
    entity = db_session.exec(select(Entity).where(col(Entity.project_id) == project.id)).one()
    assert entity.properties["note"] == "statline"
