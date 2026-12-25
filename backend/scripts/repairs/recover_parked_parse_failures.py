"""Recover parked parse-failure records/relations into the graph, no LLM cost.

The extractor parks any record/relation it cannot validate as a
``record_parse_failure`` / ``relation_parse_failure`` observation, keeping the
raw item verbatim -- precisely so it can be re-parsed later without paying for
a new extraction (see the ``DocumentExtraction`` docstring). After the schema's
teacher-drift tolerance was widened (surface_form/text/mention mention keys,
[{key,value}] attribute lists, entity_type/type variants), every parked item
re-parses. This script re-parses them, groups by document, and projects the
survivors through the SAME single-pass persistence path live extraction uses
(entity resolution + contributions + lineage + typed properties + relation
binding). Re-projecting a document replaces its parked observations, so
recovered records drop out of the parse-failure queue automatically.

Convergent by construction: entity resolution merges a recovered record into
its existing entity instead of duplicating, and a recovered relation whose
endpoint is not in its document's recovered set simply re-parks as
endpoint-unbound (never lost). Run inside the dev env wrapper so settings load.
"""

from __future__ import annotations

import argparse
import uuid
from collections import defaultdict
from typing import Any

from sqlmodel import Session, col, create_engine, select

from backend.config import settings
from backend.core.ontology.extraction.single_pass import persist_document_extraction
from backend.models.knowledge.ontology_resolution_observations import (
    RESOLUTION_UNRESOLVED,
    OntologyRawObservation,
)
from backend.modules.ontology.foundry.records import (
    ENTITY_RECORD_PROMPT_VERSION,
    DocumentExtraction,
    EntityRecord,
    RecordRelation,
)

_RECORD_KIND = "record_parse_failure"
_RELATION_KIND = "relation_parse_failure"


def _load_item(observation: OntologyRawObservation) -> dict[str, Any] | None:
    raw = observation.raw_value if isinstance(observation.raw_value, dict) else {}
    item = raw.get("item")
    return item if isinstance(item, dict) else None


def recover(session: Session, *, batch_size: int, dry_run: bool) -> dict[str, int]:
    # Group every unresolved parse-failure observation by its document.
    stmt = (
        select(OntologyRawObservation)
        .where(
            col(OntologyRawObservation.observation_kind).in_(
                [_RECORD_KIND, _RELATION_KIND]
            )
        )
        .where(col(OntologyRawObservation.resolution_status) == RESOLUTION_UNRESOLVED)
    )
    by_document: dict[
        tuple[uuid.UUID, uuid.UUID | None, uuid.UUID], dict[str, list]
    ] = defaultdict(lambda: {"records": [], "relations": []})
    for observation in session.scalars(stmt):
        document_id = observation.source_asset_id
        if document_id is None:
            continue
        item = _load_item(observation)
        if item is None:
            continue
        key = (observation.project_id, observation.tenant_id, document_id)
        bucket = by_document[key]
        if observation.observation_kind == _RECORD_KIND:
            bucket["records"].append(item)
        else:
            bucket["relations"].append(item)

    totals = {
        "documents": 0,
        "records_reparsed": 0,
        "relations_reparsed": 0,
        "entities_written": 0,
        "edges_written": 0,
        "documents_failed": 0,
    }
    docs = list(by_document.items())
    for index, ((project_id, tenant_id, document_id), bucket) in enumerate(docs, 1):
        records: list[EntityRecord] = []
        for item in bucket["records"]:
            try:
                records.append(EntityRecord.model_validate(item))
            except Exception:  # noqa: BLE001 - still-malformed items stay parked
                continue
        relations: list[RecordRelation] = []
        for item in bucket["relations"]:
            try:
                relations.append(RecordRelation.model_validate(item))
            except Exception:  # noqa: BLE001
                continue
        if not records and not relations:
            continue

        extraction = DocumentExtraction(
            document_id=str(document_id),
            extraction_state="partial",
            records=records,
            relations=relations,
            notes="recovered from parked parse-failures",
            extractor={
                "extractor": "parse_failure_recovery",
                "prompt_version": ENTITY_RECORD_PROMPT_VERSION,
            },
        )
        totals["records_reparsed"] += len(records)
        totals["relations_reparsed"] += len(relations)
        if dry_run:
            totals["documents"] += 1
            continue
        try:
            with session.begin_nested():
                result = persist_document_extraction(
                    session,
                    project_id=project_id,
                    tenant_id=tenant_id,
                    document_id=document_id,
                    extraction=extraction,
                    embedding=None,
                )
                # Re-projecting the document replaces its parked observations
                # (replace-then-insert): records that now parse become entities
                # and drop out of the parse-failure queue; relations that still
                # cannot bind re-park as predicate-unresolved/endpoint-unbound
                # (recoverable via curation, never lost).
                totals["entities_written"] += int(result.get("created") or 0) + int(
                    result.get("merged") or 0
                )
                totals["edges_written"] += int(result.get("relationships") or 0)
            session.commit()
            totals["documents"] += 1
        except Exception as exc:  # noqa: BLE001 - isolate a bad document, keep going
            session.rollback()
            totals["documents_failed"] += 1
            print(f"  document {document_id} failed: {exc}")
        if index % batch_size == 0:
            print(
                f"  {index}/{len(docs)} documents; "
                f"entities+={totals['entities_written']} "
                f"edges+={totals['edges_written']}"
            )
    return totals



def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch-size", type=int, default=50)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Re-parse and count without writing to the graph.",
    )
    args = parser.parse_args(argv)

    # Register every model so FK targets (asset_materializations, referenced by
    # ontology_projection_runs) exist in the metadata the projection path compiles.
    import backend.models.registry as registry

    registry.register_models()

    engine = create_engine(
        settings.database_url.replace("+asyncpg", ""), pool_pre_ping=True
    )
    with Session(engine) as session:
        totals = recover(
            session, batch_size=args.batch_size, dry_run=args.dry_run
        )
    print("recovery complete:", totals)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
