"""Snapshot ingest: records become entities and relations, idempotently."""

from __future__ import annotations

from pathlib import Path

from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_resolution_decisions import EntityMergeHistory
from backend.models.knowledge.relationship_type_definitions import (
    RelationshipTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.foundry.datasets import (
    write_jsonl,
    write_snapshot_manifest,
)
from backend.scripts.ontology.ontology_snapshot_ingest import (
    ingest_snapshot,
    ingest_snapshot_relations,
)


def _snapshot(tmp_path: Path) -> Path:
    extraction = {
        "document_id": "doc-1",
        "extraction_state": "complete",
        "records": [
            {
                "record_id": "r1",
                "canonical_name": "Mark Millbrook, M.D.",
                "entity_type": "person",
                "aliases": ["Dr. M", "the deponent"],
                "roles": ["witness"],
                "attributes": {"specialty": "cardiology"},
                "mentions": [
                    {"surface": "Dr. M", "context": "Dr. M testified."},
                    {
                        "surface": "Mark Millbrook, M.D.",
                        "context": "Mark Millbrook, M.D. was retained.",
                    },
                ],
                "salient_context": ["Case No. 24-CV-118"],
            },
            {
                "record_id": "r2",
                "canonical_name": "Acme Health",
                "entity_type": "organization",
                "aliases": [],
                "roles": [],
                "attributes": {},
                "mentions": [{"surface": "Acme Health", "context": "Acme Health billed."}],
                "salient_context": [],
            },
        ],
        "relations": [],
    }
    files = {
        "extractions.jsonl": write_jsonl(tmp_path / "extractions.jsonl", [extraction]),
        "coref_pairs.jsonl": write_jsonl(tmp_path / "coref_pairs.jsonl", []),
        "failures.jsonl": write_jsonl(tmp_path / "failures.jsonl", []),
    }
    write_snapshot_manifest(
        tmp_path, files=files, prompt_version="er-v1", provenance={"provider": "test"}
    )
    return tmp_path


def test_ingest_creates_entities_and_is_idempotent(
    db_session: Session, project: Project, tmp_path: Path
) -> None:
    snapshot = _snapshot(tmp_path)

    first = ingest_snapshot(db_session, snapshot_dir=snapshot, project=project)
    assert first == {"records": 2, "ingested": 2, "skipped_existing": 0, "types_aliased": 0}

    entities = db_session.exec(select(Entity).where(col(Entity.project_id) == project.id)).all()
    assert {e.canonical_name for e in entities} == {"Mark Millbrook, M.D.", "Acme Health"}
    doctor = next(e for e in entities if e.entity_type == "person")
    assert doctor.aliases == ["Dr. M", "the deponent"]
    assert doctor.mention_count == 2
    assert doctor.properties["specialty"] == "cardiology"
    assert doctor.properties["salient_context"] == "Case No. 24-CV-118"
    assert doctor.properties["__ingest_key__"] == "doc-1:r1"

    again = ingest_snapshot(db_session, snapshot_dir=snapshot, project=project)
    assert again == {"records": 2, "ingested": 0, "skipped_existing": 2, "types_aliased": 0}


def test_ingest_stamps_source_provenance(db_session, project, tmp_path) -> None:
    snapshot = _snapshot(tmp_path)
    ingest_snapshot(
        db_session,
        snapshot_dir=snapshot,
        project=project,
        provenance_by_doc={"doc-1": {"url": "https://example.com/p", "title": "Page"}},
    )
    entities = db_session.exec(select(Entity).where(col(Entity.project_id) == project.id)).all()
    for entity in entities:
        assert entity.properties["__source_url__"] == "https://example.com/p"
        assert entity.properties["__source_title__"] == "Page"


def _read_extractions(snapshot: Path) -> list[dict]:
    import json

    with (snapshot / "extractions.jsonl").open() as fh:
        return [json.loads(line) for line in fh if line.strip()]


def _snapshot_with_relations(tmp_path: Path) -> Path:
    snapshot = _snapshot(tmp_path)
    extraction = _read_extractions(snapshot)[0]
    extraction["relations"] = [
        {
            "subject_record_id": "r1",
            "object_record_id": "r2",
            "predicate": "Works At",
            "polarity": "asserted",
            "qualifiers": {"role": "expert witness"},
            "evidence_context": "Dr. M was retained by Acme Health.",
        },
        {
            # Self-relation: an attribute assertion, not an edge.
            "subject_record_id": "r1",
            "object_record_id": "r1",
            "predicate": "plays_position",
            "polarity": "asserted",
        },
        {
            # Negated relations assert absence; drawing them would lie.
            "subject_record_id": "r1",
            "object_record_id": "r2",
            "predicate": "competes_for",
            "polarity": "negated",
        },
        {
            "subject_record_id": "r1",
            "object_record_id": "r-missing",
            "predicate": "attends",
            "polarity": "asserted",
        },
    ]
    write_jsonl(snapshot / "extractions.jsonl", [extraction])
    return snapshot


def test_ingest_relations_creates_edges_idempotently(
    db_session: Session, project: Project, tmp_path: Path
) -> None:
    snapshot = _snapshot_with_relations(tmp_path)
    ingest_snapshot(db_session, snapshot_dir=snapshot, project=project, verify=False)

    first = ingest_snapshot_relations(db_session, snapshot_dir=snapshot, project=project)
    assert first == {
        "relations": 4,
        "ingested": 1,
        "skipped_existing": 0,
        "skipped_self": 1,
        "skipped_non_asserted": 1,
        "unresolved_endpoints": 1,
        "predicates_governed": 0,
    }

    edges = db_session.exec(
        select(EntityRelationship).where(col(EntityRelationship.project_id) == project.id)
    ).all()
    assert len(edges) == 1
    edge = edges[0]
    entities = {
        e.canonical_name: e
        for e in db_session.exec(select(Entity).where(col(Entity.project_id) == project.id)).all()
    }
    assert edge.from_entity_id == entities["Mark Millbrook, M.D."].id
    assert edge.to_entity_id == entities["Acme Health"].id
    assert edge.relationship_type == "works_at"
    assert edge.properties["predicate_surface"] == "Works At"
    assert edge.properties["qualifiers"] == {"role": "expert witness"}
    assert edge.properties["__ingest_key__"] == "doc-1:r1:works_at:r2"

    again = ingest_snapshot_relations(db_session, snapshot_dir=snapshot, project=project)
    assert again["ingested"] == 0
    assert again["skipped_existing"] == 1


def test_ingest_relations_follows_merge_history_to_keeper(
    db_session: Session, project: Project, tmp_path: Path
) -> None:
    snapshot = _snapshot_with_relations(tmp_path)
    ingest_snapshot(db_session, snapshot_dir=snapshot, project=project, verify=False)
    entities = {
        e.canonical_name: e
        for e in db_session.exec(select(Entity).where(col(Entity.project_id) == project.id)).all()
    }
    retired = entities["Acme Health"]
    keeper = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Acme Health System",
        aliases=["Acme Health"],
        properties={},
        mention_count=5,
    )
    db_session.add(keeper)
    db_session.flush()
    retired.archived_at = utcnow()
    db_session.add(retired)
    db_session.add(
        EntityMergeHistory(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="organization",
            keeper_entity_id=keeper.id,
            retired_entity_id=retired.id,
            keeper_entity_snapshot_before={},
            retired_entity_snapshot_before={},
            keeper_entity_snapshot_after={},
            merged_at=utcnow(),
        )
    )
    db_session.flush()

    counts = ingest_snapshot_relations(db_session, snapshot_dir=snapshot, project=project)

    assert counts["ingested"] == 1
    edge = db_session.exec(
        select(EntityRelationship).where(col(EntityRelationship.project_id) == project.id)
    ).one()
    assert edge.to_entity_id == keeper.id


def test_ingest_relations_resolves_governed_predicates(
    db_session: Session, project: Project, tmp_path: Path
) -> None:
    db_session.add(
        RelationshipTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="employed_by",
            display_name="Employed by",
            from_entity_type="person",
            to_entity_type="organization",
            cardinality="many_to_one",
            predicate_aliases=["works_at"],
        )
    )
    db_session.flush()
    snapshot = _snapshot_with_relations(tmp_path)
    ingest_snapshot(db_session, snapshot_dir=snapshot, project=project, verify=False)

    counts = ingest_snapshot_relations(db_session, snapshot_dir=snapshot, project=project)

    assert counts["predicates_governed"] == 1
    edge = db_session.exec(
        select(EntityRelationship).where(col(EntityRelationship.project_id) == project.id)
    ).one()
    assert edge.relationship_type == "employed_by"
