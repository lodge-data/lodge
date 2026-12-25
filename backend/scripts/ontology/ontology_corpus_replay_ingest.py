"""Replay a cached extraction snapshot through Lodge's document pipeline.

Unlike ``ontology_snapshot_ingest`` (a raw-SQL bulk loader that bypasses
the product write path), this script drives the REAL pipeline for every
corpus document: a ``Document`` asset with chunks, an
``OntologyProjectionRun`` envelope, entity writes through the source
contribution model (``OntologyEntityContribution`` + property
provenance), profile materialization, and declared relationships through
the governed relationship projector. The extractor's cached output is
the replay source, so no LLM is called.

With ``--text-corpus`` the document's full text is ingested through the
REAL chunk+embed golden path (``IngestionPipeline.process_file``:
Unstructured chunking + chunk embeddings + vector store), so the source
is searchable for RAG; the ontology entities then project onto that real
document. Existing stub documents (from a text-less replay) are upgraded
in place. Without ``--text-corpus`` it falls back to a document-level
stub built from the extracted mention context -- the ontology still
works, but the source is not RAG-searchable.

Per-document entity evidence is recorded at document granularity
(``chunk_id=None``): the cached records reference whole documents. The
extractor's cached output is the entity/relation source, so no LLM is
called; the embedder is the project's active embedding model.
Cross-document dedup stays with resolution, as in the live lane.

Usage:
    python -m backend.scripts.ontology.ontology_corpus_replay_ingest \
        --snapshot ~/runs/snapshot-001 --project-id <uuid> \
        [--corpus provenance.jsonl] [--text-corpus fulltext.jsonl] [--limit 1000]
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import os
import sys
import uuid
from pathlib import Path
from typing import Any, Callable

from sqlalchemy import text
from sqlmodel import Session

from backend.config import settings
from backend.core.embeddings.factory import build_embedding_provider
from backend.core.ingestion.pipeline import IngestionPipeline
from backend.core.ingestion.tracker import compute_hash, find_existing
from backend.core.llm.dispatch import get_active_embedder
from backend.core.ontology.provenance.properties import document_chunk_source_locator
from backend.core.ontology.table_prose_filter import (
    document_has_web_table,
    is_table_like_prose,
)
from backend.core.vectors.pgvector import PgVectorStore

# The mapper cannot configure unless every FK-referenced table is
# registered; backend.models.__init__ does not import these.
from backend.models.access.users import User  # noqa: F401
from backend.models.assets.materializations import AssetMaterialization  # noqa: F401
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.pipelines.pipeline_runs import PipelineRun  # noqa: F401
from backend.models.pipelines.runs import ManagedPipelineRun  # noqa: F401
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.document_projectors.entity import (
    DOCUMENT_ENTITY_PROJECTOR_KEY,
    document_entity_projector_id,
    document_entity_write_scope,
)
from backend.modules.ontology.document_projectors.relationship import (
    document_relationship_projector_id,
    document_relationship_write_scope,
    project_document_declared_relationship,
)
from backend.modules.ontology.entity_profiles.service import (
    materialize_entity_profiles_for_ids,
)
from backend.modules.ontology.entity_type_core import (
    entity_type_alias_map,
    resolve_entity_type,
)
from backend.modules.ontology.foundry.datasets import read_jsonl, verify_snapshot
from backend.modules.ontology.projection.contract import (
    complete_projection_run,
    start_projection_run,
)
from backend.modules.ontology.relationship_core import (
    normalize_predicate,
    project_relationship_definitions,
)
from backend.modules.ontology.source_entities.contributions import (
    document_entity_contribution_key,
    entity_record_within_contract_limits,
    project_source_entity_contribution,
    upsert_source_entity_contribution,
)
from backend.modules.web_corpus.text_cleaning import strip_nul_json
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine

logger = logging.getLogger(__name__)

REPLAY_TRIGGER_KIND = "web_corpus_snapshot_replay"


def build_ingestion_pipeline(session_factory: Callable[[], Session]) -> IngestionPipeline:
    """The real document-ingestion pipeline (chunk + embed + vector store).

    Mirrors the worker's wiring so replay drives the SAME golden path a live
    ingest uses -- no handrolled chunking. ``get_active_embedder`` resolves to
    the project's active embedding model (gemini-embedding-001 here). Degrades
    to ``embedder=None`` (document + chunks stored, marked pending_embedding)
    when no embedding model is active, rather than failing the whole replay.
    """

    embedder = None
    vectors = None
    # Chunk vectors must land in the SAME database as the documents/entities
    # this replay writes (LODGE_DATABASE_URL), not the app's default pgvector
    # DB -- otherwise RAG and the ontology would point at different stores. The
    # demo app must read RAG from this same database.
    pgvector_conn = os.environ.get("LODGE_DATABASE_URL") or settings.pgvector_connection_string
    try:
        with session_factory() as session:
            embedder = build_embedding_provider(get_active_embedder(session))
        vectors = PgVectorStore(connection_string=pgvector_conn)
    except RuntimeError as exc:
        if "embedding" not in str(exc).lower():
            raise
        logger.warning(
            "no active embedding model; documents will be stored without RAG "
            "embeddings (pending_embedding): %s",
            exc,
        )
    object_storage = None
    try:
        from backend.modules.object_storage.factory import get_object_storage

        object_storage = get_object_storage()
    except Exception:
        logger.warning("object storage unavailable; full-text ingestion may fail", exc_info=True)
    return IngestionPipeline(
        embedder=embedder,
        vectors=vectors,
        session_factory=session_factory,
        object_storage=object_storage,
    )


def _upsert_stub_document(
    session: Session,
    *,
    project: Project,
    source_path: str,
    title: str,
    body: str,
    extra_metadata: dict[str, Any],
) -> Document:
    """Fallback when a document has no full text: a doc-level stub with one
    chunk built from the extracted mention context, so entities still project
    with provenance even when RAG ingestion is unavailable for that doc."""

    document = find_existing(session, source_path, project.id)
    if document is None:
        document = Document(
            tenant_id=project.tenant_id,
            title=title[:500],
            source_path=source_path,
            mime_type="text/markdown",
            project_id=project.id,
            content_hash=compute_hash(body.encode("utf-8")),
            chunk_count=1,
            processing_status="complete",
            kind="text",
            extra_metadata=extra_metadata,
        )
    else:
        document.title = title[:500]
        document.content_hash = compute_hash(body.encode("utf-8"))
        document.chunk_count = 1
        document.processing_status = "complete"
        document.extra_metadata = extra_metadata
    session.add(document)
    session.flush()
    existing_chunk = session.execute(
        text("SELECT 1 FROM document_chunks WHERE document_id = :doc LIMIT 1"),
        {"doc": document.id},
    ).first()
    if existing_chunk is None:
        session.add(
            DocumentChunk(
                document_id=document.id,
                chunk_index=0,
                content=body[:200_000],
                token_count=len(body.split()),
                metadata_json={"replay_source": REPLAY_TRIGGER_KIND},
                tenant_id=project.tenant_id,
            )
        )
        session.flush()
    return document


class _FullTextCorpus:
    """On-demand full-text lookup over a ``{id, text}`` JSONL corpus.

    Indexes byte offsets in one streaming pass so the (multi-hundred-MB)
    corpus is never held resident -- only ``{id: offset}`` -- then reads each
    document's text on demand by seeking. Keeps one open handle for the run.
    """

    def __init__(self, path: Path) -> None:
        self._fh = path.open("rb")
        self._offsets: dict[str, int] = {}
        offset = self._fh.tell()
        for raw in self._fh:
            try:
                doc_id = json.loads(raw).get("id")
            except (ValueError, AttributeError):
                doc_id = None
            if doc_id:
                self._offsets[str(doc_id)] = offset
            offset = self._fh.tell()

    def __len__(self) -> int:
        return len(self._offsets)

    def get(self, doc_id: str) -> str | None:
        offset = self._offsets.get(doc_id)
        if offset is None:
            return None
        self._fh.seek(offset)
        try:
            row = json.loads(self._fh.readline())
        except ValueError:
            return None
        text = row.get("text")
        return str(text) if text else None

    def close(self) -> None:
        self._fh.close()


def replay_document(
    session: Session,
    *,
    project: Project,
    document_id: str,
    records: list[dict[str, Any]],
    relations: list[dict[str, Any]],
    provenance: dict[str, str],
    alias_map: dict[str, str],
    relationship_definitions: list[Any],
    full_text: str | None = None,
    pipeline: IngestionPipeline | None = None,
    loop: asyncio.AbstractEventLoop | None = None,
) -> dict[str, int]:
    """Run one corpus document through the full pipeline write path.

    When the document's full text is available and an ingestion pipeline is
    provided, the text is ingested through the REAL golden path (Unstructured
    chunking + chunk embeddings + vector store) so it is searchable for RAG;
    the ontology entities then project onto that real document. Without full
    text (or pipeline) it falls back to a document-level stub so the ontology
    still works -- but then the source is not RAG-searchable.
    """

    # Crawled pages can carry NUL bytes through the extraction JSON into
    # every string assembled below (body, title, evidence, properties);
    # Postgres rejects them outright, so a single poisoned document would
    # otherwise fail on every replay pass. The live web-corpus path cleans
    # with the same helper.
    records = strip_nul_json(records)
    relations = strip_nul_json(relations)
    provenance = strip_nul_json(provenance)
    counts = {
        "entities": 0,
        "relationships": 0,
        "records_skipped": 0,
        "relations_skipped": 0,
        "table_like_records_skipped": 0,
    }
    body = (
        "\n\n".join(
            str(mention.get("context") or "")
            for record in records
            for mention in (record.get("mentions") or [])
        ).strip()
        or f"web corpus document {document_id}"
    )
    title = provenance.get("title") or f"Web corpus document {document_id}"
    source_path = f"web-corpus/{document_id}"
    extra_metadata = {
        "source_url": provenance.get("url"),
        "web_corpus_document_id": document_id,
        "replay": True,
    }
    document = None
    if pipeline is not None and loop is not None and full_text and full_text.strip():
        # Real golden-path ingestion of the full text: chunk + embed for RAG.
        # process_file runs in its own session/transaction (idempotent by
        # content hash), so it commits the Document + chunks independently of
        # this replay's per-document savepoint; we then read the committed
        # document and project the ontology entities onto it.
        # Postgres rejects NUL bytes in text columns; strip them before the
        # full text reaches process_file's Document/chunk inserts.
        cleaned_text = full_text.replace("\x00", "")
        loop.run_until_complete(
            pipeline.process_file(
                filename=source_path,
                data=cleaned_text.encode("utf-8"),
                mime_type="text/markdown",
                project_id=project.id,
                title=title[:500],
                extra_metadata=extra_metadata,
            )
        )
        document = find_existing(session, source_path, project.id)
    if document is None:
        # No full text (or ingestion produced no document): keep the ontology
        # working with a document-level stub. The source is not RAG-searchable
        # in this case -- surfaced by processing the full-text corpus instead.
        document = _upsert_stub_document(
            session,
            project=project,
            source_path=source_path,
            title=title,
            body=body,
            extra_metadata=extra_metadata,
        )

    table_backed_source = document_has_web_table(
        session,
        document_id=document.id,
        project_id=project.id,
        source_url=provenance.get("url"),
    )

    entity_run, envelope = start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=document.id,
        trigger_kind=REPLAY_TRIGGER_KIND,
        projector_id=document_entity_projector_id(document.id),
        write_scope=document_entity_write_scope(document.id),
        metadata={"web_corpus_document_id": document_id},
    )
    entity_by_record_id: dict[str, uuid.UUID] = {}
    entity_ids: set[uuid.UUID] = set()
    for record in records:
        name = str(record.get("canonical_name") or "").strip()
        raw_type = str(record.get("entity_type") or "").strip()
        if not name or not raw_type:
            continue
        entity_type = resolve_entity_type(raw_type, alias_map)
        if not entity_record_within_contract_limits(name, entity_type):
            # Extraction noise (e.g. a whole roster table captured as one
            # record "name") violates the contribution contract; skip the
            # record loudly instead of failing the whole document forever
            # or truncating noise into a fake entity.
            counts["records_skipped"] += 1
            logger.warning(
                "skipping contract-violating record in corpus document %s: name length %d, type %r",
                document_id,
                len(name),
                entity_type,
            )
            continue
        context = " ".join(
            str(mention.get("context") or "") for mention in (record.get("mentions") or [])[:2]
        )[:600]
        if table_backed_source and is_table_like_prose(
            context,
            source_title=provenance.get("title") or "",
        ):
            counts["records_skipped"] += 1
            counts["table_like_records_skipped"] += 1
            continue
        properties = {str(k): str(v) for k, v in (record.get("attributes") or {}).items()}
        if provenance.get("url"):
            properties["__source_url__"] = str(provenance["url"])[:1000]
        if provenance.get("title"):
            properties["__source_title__"] = str(provenance["title"])[:500]
        contribution = upsert_source_entity_contribution(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            contribution_key=document_entity_contribution_key(
                document_id=document.id,
                chunk_id=None,
                entity_type=entity_type,
                name=name,
                context=context,
            ),
            extractor_id=DOCUMENT_ENTITY_PROJECTOR_KEY,
            entity_type=entity_type,
            entity_name=name,
            entity_properties=properties,
            evidence_text=context or body[:500],
            evidence_locator=document_chunk_source_locator(chunk_id=None),
            projection_envelope=envelope,
        )
        outcome = project_source_entity_contribution(
            session,
            contribution=contribution,
            source_document_id=document.id,
            emitter={"kind": "system", "tool_name": REPLAY_TRIGGER_KIND},
            projection_envelope=envelope,
        )
        record_id = str(record.get("record_id") or "")
        if record_id:
            entity_by_record_id[record_id] = outcome.entity.id
        entity_ids.add(outcome.entity.id)
        counts["entities"] += 1
    if entity_ids:
        materialize_entity_profiles_for_ids(
            session,
            entity_ids,
            generate_llm_summaries=False,
        )
    complete_projection_run(session, entity_run)

    if relations:
        rel_run, rel_envelope = start_projection_run(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind=AssetKind.DOCUMENT,
            source_asset_id=document.id,
            trigger_kind=REPLAY_TRIGGER_KIND,
            projector_id=document_relationship_projector_id(document.id),
            write_scope=document_relationship_write_scope(document.id),
            metadata={"web_corpus_document_id": document_id},
        )
        for relation in relations:
            subject = str(relation.get("subject_record_id") or "")
            obj = str(relation.get("object_record_id") or "")
            predicate = normalize_predicate(str(relation.get("predicate") or ""))
            polarity = str(relation.get("polarity") or "asserted")
            from_id = entity_by_record_id.get(subject)
            to_id = entity_by_record_id.get(obj)
            if (
                not predicate
                or polarity != "asserted"
                or from_id is None
                or to_id is None
                or from_id == to_id
            ):
                counts["relations_skipped"] += 1
                continue
            project_document_declared_relationship(
                session,
                project_id=project.id,
                from_entity_id=from_id,
                to_entity_id=to_id,
                relationship_type=predicate,
                relationship_properties=dict(relation.get("qualifiers") or {}),
                evidence_summary=str(relation.get("evidence_context") or "")[:600],
                projection_envelope=rel_envelope,
                relationship_definitions=relationship_definitions,
            )
            counts["relationships"] += 1
        complete_projection_run(session, rel_run)
    return counts


def replay_snapshot(
    session: Session,
    *,
    snapshot_dir: Path,
    project: Project,
    provenance_by_doc: dict[str, dict[str, str]] | None = None,
    text_by_doc: _FullTextCorpus | None = None,
    pipeline: IngestionPipeline | None = None,
    loop: asyncio.AbstractEventLoop | None = None,
    shard_index: int = 0,
    shard_count: int = 1,
    limit: int = 0,
    verify: bool = True,
) -> dict[str, int]:
    if verify:
        verify_snapshot(snapshot_dir)
    alias_map = entity_type_alias_map(session, project_id=project.id)
    relationship_definitions = project_relationship_definitions(session, project_id=project.id)
    full_text_mode = pipeline is not None and loop is not None and bool(text_by_doc)
    if full_text_mode:
        # Re-ingest stub documents with full text: a doc counts as done only
        # once it has a real (non-stub) chunk, so the ~41k mention-snippet stubs
        # are upgraded. process_file deletes the stub chunk on real ingestion,
        # so a surviving replay-stub-only doc is still pending full-text.
        already_rows = session.execute(
            text(
                "SELECT d.metadata->>'web_corpus_document_id' AS key FROM documents d "
                "WHERE d.project_id = :project_id "
                "AND d.metadata->>'web_corpus_document_id' IS NOT NULL "
                "AND EXISTS (SELECT 1 FROM document_chunks c WHERE c.document_id = d.id "
                "AND (c.metadata_json->>'replay_source') IS DISTINCT FROM :stub_marker)"
            ),
            {"project_id": project.id, "stub_marker": REPLAY_TRIGGER_KIND},
        )
    else:
        already_rows = session.execute(
            text(
                "SELECT metadata->>'web_corpus_document_id' AS key FROM documents "
                "WHERE project_id = :project_id "
                "AND metadata->>'web_corpus_document_id' IS NOT NULL"
            ),
            {"project_id": project.id},
        )
    already = {row.key for row in already_rows}
    totals = {
        "documents": 0,
        "skipped_existing": 0,
        "entities": 0,
        "relationships": 0,
        "records_skipped": 0,
        "relations_skipped": 0,
        "errors": 0,
    }
    for extraction in read_jsonl(snapshot_dir / "extractions.jsonl"):
        if str(extraction.get("extraction_state") or "") != "complete":
            continue
        document_id = str(extraction.get("document_id") or "")
        if not document_id:
            continue
        if shard_count > 1:
            # Deterministic, salt-free hash so N parallel workers partition the
            # corpus disjointly (each owns documents where hash % count == index)
            # -- no collisions, no shared-doc double-work.
            bucket = (
                int.from_bytes(hashlib.blake2b(document_id.encode(), digest_size=8).digest(), "big")
                % shard_count
            )
            if bucket != shard_index:
                continue
        if document_id in already:
            totals["skipped_existing"] += 1
            continue
        try:
            with session.begin_nested():
                counts = replay_document(
                    session,
                    project=project,
                    document_id=document_id,
                    records=list(extraction.get("records") or []),
                    relations=list(extraction.get("relations") or []),
                    provenance=(provenance_by_doc or {}).get(document_id) or {},
                    alias_map=alias_map,
                    relationship_definitions=relationship_definitions,
                    full_text=(text_by_doc.get(document_id) if text_by_doc is not None else None),
                    pipeline=pipeline,
                    loop=loop,
                )
        except Exception:
            # One malformed document must not abort a 287k-doc replay;
            # the savepoint rollback keeps the session usable and the
            # document retries on the next run.
            logger.exception("replay failed for corpus document %s", document_id)
            totals["errors"] += 1
            if totals["errors"] >= 25 and totals["documents"] == 0:
                # Nothing has succeeded: this is an environment fault
                # (imports, schema, connectivity), not bad documents.
                raise RuntimeError(
                    "replay aborting: first 25 documents all failed; see logged exceptions"
                ) from None
            continue
        session.commit()
        already.add(document_id)
        totals["documents"] += 1
        for key in ("entities", "relationships", "records_skipped", "relations_skipped"):
            totals[key] += counts[key]
        if totals["documents"] % 100 == 0:
            print(json.dumps({"progress": totals}), flush=True)
        if limit and totals["documents"] >= limit:
            break
    return totals


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", required=True)
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--corpus", default=None, help="provenance jsonl (id,url,title)")
    parser.add_argument(
        "--text-corpus",
        default=None,
        help=(
            "full-text jsonl (id,text). When given, each document is ingested "
            "through the real chunk+embed pipeline for RAG and existing stub "
            "documents are upgraded; without it, only the ontology is replayed."
        ),
    )
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument(
        "--shard-count",
        type=int,
        default=1,
        help="total parallel workers; each processes docs where hash(id) %% count == index",
    )
    parser.add_argument(
        "--shard-index", type=int, default=0, help="this worker's index in [0, count)"
    )
    parser.add_argument("--no-verify", action="store_true")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)

    engine = create_ontology_cli_engine()

    def session_factory() -> Session:
        return Session(engine)

    provenance_by_doc = None
    if args.corpus:
        provenance_by_doc = {
            str(row["id"]): {
                key: str(value)
                for key, value in (("url", row.get("url")), ("title", row.get("title")))
                if value
            }
            for row in read_jsonl(Path(args.corpus))
            if row.get("id") and (row.get("url") or row.get("title"))
        }
    text_by_doc = None
    pipeline = None
    loop = None
    if args.text_corpus:
        # Streaming offset index, not a resident dict: the full-text corpus is
        # hundreds of MB, so hold only {id: offset} and read each body on demand.
        text_by_doc = _FullTextCorpus(Path(args.text_corpus))
        pipeline = build_ingestion_pipeline(session_factory)
        loop = asyncio.new_event_loop()

    try:
        with session_factory() as session:
            project = session.get(Project, uuid.UUID(args.project_id))
            if project is None:
                print(f"project {args.project_id} not found", file=sys.stderr)
                return 1
            totals = replay_snapshot(
                session,
                snapshot_dir=Path(args.snapshot),
                project=project,
                provenance_by_doc=provenance_by_doc,
                text_by_doc=text_by_doc,
                pipeline=pipeline,
                loop=loop,
                shard_index=args.shard_index,
                shard_count=args.shard_count,
                limit=args.limit,
                verify=not args.no_verify,
            )
            session.commit()
    finally:
        if loop is not None:
            loop.close()
        if text_by_doc is not None:
            text_by_doc.close()
    print(json.dumps(totals))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
