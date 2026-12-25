"""Ingest a foundry extraction snapshot into a project's entity store.

Each consolidated entity record in ``extractions.jsonl`` becomes one
``Entity`` row carrying the canonical name, the full alias set, and
provenance (document id, record id, roles, salient context) -- the same
shape the asset-boundary projection lane produces, so resolution,
revisions, and the admin UI operate on snapshot-extracted entities
exactly as they do on product-ingested ones.

Document-level ``relations`` become ``EntityRelationship`` rows: each
endpoint record id is resolved to its ingested entity (following merge
history when resolution has already retired an endpoint into a keeper),
and surface predicates resolve against the project's governed
relationship vocabulary, falling back to the normalized surface form
for predicates the project has not governed yet.

Idempotent by ingest key: a record's ``{document_id}:{record_id}`` is
stamped into ``properties.__ingest_key__`` (double-underscore properties
are excluded from embedding renderings), and rows whose key already
exists in the project are skipped, so re-running after a partial ingest
or an extended snapshot only adds what is new. Relations carry their own
``{document_id}:{subject}:{predicate}:{object}`` ingest key.

Usage:
    python -m backend.scripts.ontology.ontology_snapshot_ingest \
        --snapshot snapshots/run-001 --project-id <uuid>
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from backend.models.knowledge.relationship_type_definitions import (
        RelationshipTypeDefinition,
    )

from sqlalchemy import text
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.ontology.entity_type_core import (
    entity_type_alias_map,
    resolve_entity_type,
)
from backend.modules.ontology.foundry.datasets import read_jsonl, verify_snapshot
from backend.modules.ontology.relationship_core import (
    normalize_predicate,
    resolve_predicate,
)
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine


def ingest_snapshot(
    session: Session,
    *,
    snapshot_dir: Path,
    project: Project,
    limit: int = 0,
    commit_every: int = 0,
    verify: bool = True,
    provenance_by_doc: dict[str, dict] | None = None,
) -> dict[str, int]:
    """Create one entity per snapshot record; returns summary counts.

    ``verify=False`` skips the manifest hash check -- needed when
    ingesting mid-harvest, while an extraction window is still appending
    to ``extractions.jsonl`` and the manifest is legitimately stale.
    Per-record idempotency (ingest keys) makes this safe; the next
    breaker exit rewrites the manifest.
    """

    if verify:
        verify_snapshot(snapshot_dir)
    existing = {
        row.key
        for row in session.execute(
            text(
                "SELECT properties->>'__ingest_key__' AS key FROM entities "
                "WHERE project_id = :project_id "
                "AND properties->>'__ingest_key__' IS NOT NULL"
            ),
            {"project_id": project.id},
        )
    }
    # Canonicalize open-vocabulary extracted types through the project's
    # governed alias map (type-scoped resolution can never merge entities
    # split across variant types like team / sports_team).
    alias_map = entity_type_alias_map(session, project_id=project.id)
    counts = {"records": 0, "ingested": 0, "skipped_existing": 0, "types_aliased": 0}
    for extraction in read_jsonl(snapshot_dir / "extractions.jsonl"):
        document_id = str(extraction.get("document_id") or "")
        for record in extraction.get("records") or []:
            counts["records"] += 1
            ingest_key = f"{document_id}:{record.get('record_id')}"
            if ingest_key in existing:
                counts["skipped_existing"] += 1
                continue
            properties = {str(k): str(v) for k, v in (record.get("attributes") or {}).items()}
            properties["__ingest_key__"] = ingest_key
            properties["__source_document__"] = document_id
            doc_provenance = (provenance_by_doc or {}).get(document_id) or {}
            if doc_provenance.get("url"):
                properties["__source_url__"] = str(doc_provenance["url"])[:1000]
            if doc_provenance.get("title"):
                properties["__source_title__"] = str(doc_provenance["title"])[:500]
            if record.get("roles"):
                properties["roles"] = ", ".join(record["roles"])
            if record.get("salient_context"):
                properties["salient_context"] = " | ".join(record["salient_context"])
            raw_type = str(record.get("entity_type") or "unknown")
            resolved_type = resolve_entity_type(raw_type, alias_map)
            if resolved_type != raw_type:
                counts["types_aliased"] += 1
            mentions = record.get("mentions") or []
            context_summary = " ".join(str(m.get("context") or "") for m in mentions[:2])[:600]
            # Raw SQL like the sibling ontology CLIs: one-shot scripts do
            # not import the full model registry, and the Entity mapper
            # cannot configure without every FK-referenced table loaded.
            session.execute(
                text(
                    """
                    INSERT INTO entities
                        (id, tenant_id, project_id, entity_type,
                         canonical_name, aliases, properties, mention_count,
                         source_documents, context_summary, review_status,
                         created_at, updated_at)
                    VALUES
                        (gen_random_uuid(), :tenant_id, :project_id,
                         :entity_type, :canonical_name, :aliases,
                         CAST(:properties AS jsonb), :mention_count,
                         :source_documents, :context_summary, 'accepted',
                         now(), now())
                    """
                ),
                {
                    "tenant_id": project.tenant_id,
                    "project_id": project.id,
                    "entity_type": resolved_type[:64],
                    "canonical_name": str(record.get("canonical_name") or "")[:512],
                    "aliases": [str(a) for a in (record.get("aliases") or [])],
                    "properties": json.dumps(properties, sort_keys=True),
                    "mention_count": len(mentions),
                    "source_documents": [document_id] if document_id else [],
                    "context_summary": context_summary,
                },
            )
            existing.add(ingest_key)
            counts["ingested"] += 1
            if commit_every and counts["ingested"] % commit_every == 0:
                session.commit()
            if limit and counts["ingested"] >= limit:
                session.flush()
                return counts
    session.flush()
    return counts


def ingest_snapshot_relations(
    session: Session,
    *,
    snapshot_dir: Path,
    project: Project,
    commit_every: int = 0,
) -> dict[str, int]:
    """Create one relationship per snapshot relation; returns summary counts.

    Endpoint record ids resolve through ``properties.__ingest_key__``;
    endpoints already merged away resolve to their keeper through merge
    history. Self-relations and relations whose endpoints merged into one
    entity are attribute assertions, not edges, and are skipped, as are
    non-asserted (negated) relations.
    """

    entity_by_key = {
        row.key: row.id
        for row in session.execute(
            text(
                "SELECT id, properties->>'__ingest_key__' AS key FROM entities "
                "WHERE project_id = :project_id "
                "AND properties->>'__ingest_key__' IS NOT NULL"
            ),
            {"project_id": project.id},
        )
    }
    keeper_of = {
        row.retired_entity_id: row.keeper_entity_id
        for row in session.execute(
            text(
                "SELECT retired_entity_id, keeper_entity_id "
                "FROM entity_merge_history WHERE project_id = :project_id"
            ),
            {"project_id": project.id},
        )
    }
    live = {
        row.id
        for row in session.execute(
            text("SELECT id FROM entities WHERE project_id = :project_id AND archived_at IS NULL"),
            {"project_id": project.id},
        )
    }

    def _resolve_endpoint(entity_id: uuid.UUID | None) -> uuid.UUID | None:
        seen: set[uuid.UUID] = set()
        while entity_id is not None and entity_id not in live:
            if entity_id in seen:
                return None
            seen.add(entity_id)
            entity_id = keeper_of.get(entity_id)
        return entity_id

    existing = {
        row.key
        for row in session.execute(
            text(
                "SELECT properties->>'__ingest_key__' AS key "
                "FROM entity_relationships "
                "WHERE project_id = :project_id "
                "AND properties->>'__ingest_key__' IS NOT NULL"
            ),
            {"project_id": project.id},
        )
    }
    # Duck-typed rows: resolve_predicate only reads id / name /
    # predicate_aliases / deprecated_at, and raw SQL keeps this script
    # free of full model-registry imports (see the entity INSERT note).
    definitions = cast(
        "list[RelationshipTypeDefinition]",
        [
            SimpleNamespace(
                id=row.id,
                name=row.name,
                predicate_aliases=list(row.predicate_aliases or []),
                deprecated_at=row.deprecated_at,
            )
            for row in session.execute(
                text(
                    "SELECT id, name, predicate_aliases, deprecated_at "
                    "FROM relationship_type_definitions "
                    "WHERE project_id = :project_id"
                ),
                {"project_id": project.id},
            )
        ],
    )
    counts = {
        "relations": 0,
        "ingested": 0,
        "skipped_existing": 0,
        "skipped_self": 0,
        "skipped_non_asserted": 0,
        "unresolved_endpoints": 0,
        "predicates_governed": 0,
    }
    for extraction in read_jsonl(snapshot_dir / "extractions.jsonl"):
        document_id = str(extraction.get("document_id") or "")
        for relation in extraction.get("relations") or []:
            counts["relations"] += 1
            subject_rid = str(relation.get("subject_record_id") or "")
            object_rid = str(relation.get("object_record_id") or "")
            predicate = normalize_predicate(str(relation.get("predicate") or ""))
            if not subject_rid or not object_rid or not predicate:
                counts["unresolved_endpoints"] += 1
                continue
            polarity = str(relation.get("polarity") or "asserted")
            if polarity != "asserted":
                counts["skipped_non_asserted"] += 1
                continue
            if subject_rid == object_rid:
                counts["skipped_self"] += 1
                continue
            ingest_key = f"{document_id}:{subject_rid}:{predicate}:{object_rid}"
            if ingest_key in existing:
                counts["skipped_existing"] += 1
                continue
            from_id = _resolve_endpoint(entity_by_key.get(f"{document_id}:{subject_rid}"))
            to_id = _resolve_endpoint(entity_by_key.get(f"{document_id}:{object_rid}"))
            if from_id is None or to_id is None:
                counts["unresolved_endpoints"] += 1
                continue
            if from_id == to_id:
                counts["skipped_self"] += 1
                continue
            resolution = resolve_predicate(definitions, predicate)
            if resolution.type_name:
                counts["predicates_governed"] += 1
            properties: dict = {
                "__ingest_key__": ingest_key,
                "__source_document__": document_id,
                "predicate_surface": str(relation.get("predicate") or "")[:128],
            }
            qualifiers = relation.get("qualifiers")
            if qualifiers:
                # Qualifiers are hint metadata; a corrupt snapshot must not
                # balloon the JSONB row, so oversized payloads degrade to a
                # truncated string instead of being trusted wholesale.
                serialized_qualifiers = json.dumps(qualifiers, default=str)
                if len(serialized_qualifiers) <= 4096:
                    properties["qualifiers"] = qualifiers
                else:
                    properties["qualifiers_truncated"] = serialized_qualifiers[:4096]
            if relation.get("evidence_context"):
                properties["evidence_context"] = str(relation["evidence_context"])[:600]
            session.execute(
                text(
                    """
                    INSERT INTO entity_relationships
                        (id, tenant_id, project_id, from_entity_id,
                         to_entity_id, relationship_type, properties,
                         review_status, created_at, updated_at)
                    VALUES
                        (gen_random_uuid(), :tenant_id, :project_id,
                         :from_entity_id, :to_entity_id, :relationship_type,
                         CAST(:properties AS jsonb), 'accepted', now(), now())
                    """
                ),
                {
                    "tenant_id": project.tenant_id,
                    "project_id": project.id,
                    "from_entity_id": from_id,
                    "to_entity_id": to_id,
                    "relationship_type": (resolution.type_name or predicate)[:64],
                    "properties": json.dumps(properties, sort_keys=True, default=str),
                },
            )
            existing.add(ingest_key)
            counts["ingested"] += 1
            if commit_every and counts["ingested"] % commit_every == 0:
                session.commit()
    session.flush()
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", required=True)
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument(
        "--corpus",
        default=None,
        help="Corpus JSONL with url/title per doc id; stamps source provenance.",
    )
    parser.add_argument(
        "--no-verify",
        action="store_true",
        help="Skip manifest verification (mid-harvest ingest of a live snapshot).",
    )
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)

    with Session(create_ontology_cli_engine()) as session:
        project = session.get(Project, uuid.UUID(args.project_id))
        if project is None:
            print(f"project {args.project_id} not found", file=sys.stderr)
            return 1
        provenance_by_doc = None
        if args.corpus:
            provenance_by_doc = {
                str(row["id"]): {
                    "url": row.get("url"),
                    "title": row.get("title"),
                }
                for row in read_jsonl(Path(args.corpus))
                if row.get("url") or row.get("title")
            }
        counts = ingest_snapshot(
            session,
            snapshot_dir=Path(args.snapshot),
            project=project,
            limit=args.limit,
            commit_every=1000,
            verify=not args.no_verify,
            provenance_by_doc=provenance_by_doc,
        )
        session.commit()
        relation_counts = ingest_snapshot_relations(
            session,
            snapshot_dir=Path(args.snapshot),
            project=project,
            commit_every=1000,
        )
        session.commit()
    print(json.dumps({"entities": counts, "relations": relation_counts}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
