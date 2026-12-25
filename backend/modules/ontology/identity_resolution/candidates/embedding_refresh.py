"""Refresh entity embedding vectors with exact rendered source references."""

from __future__ import annotations

import hashlib
import io
import logging
import struct
import time
import uuid
from collections.abc import Callable, Sequence

from pgvector import Vector
from sqlalchemy import and_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlmodel import Session, col

from backend.core.ontology.branch_scope import (
    branch_scope_clause,
    current_project_branch_id,
    exact_branch_scope_clause,
)
from backend.models.base import new_uuid, utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_embeddings import EMBEDDING_DIMENSION, EntityEmbedding
from backend.modules.ontology.identity_resolution.candidates.candidate_pools import CandidatePool
from backend.modules.ontology.identity_resolution.candidates.embedding_inputs import (
    EMBEDDING_PROPERTY_VALUE_CHAR_LIMIT as EMBEDDING_PROPERTY_VALUE_CHAR_LIMIT,
)
from backend.modules.ontology.identity_resolution.candidates.embedding_inputs import (
    EmbeddingBatch,
    render_entity_input,
)
from backend.modules.ontology.identity_resolution.candidates.embedding_inputs import (
    embed_texts_adaptively as embed_texts_adaptively,
)
from backend.modules.ontology.identity_resolution.candidates.embedding_inputs import (
    render_entity_for_embedding as render_entity_for_embedding,
)
from backend.modules.ontology.identity_resolution.candidates.embedding_scope_sql import (
    branch_resource_overlay_predicate_sql,
    branch_scope_sql_params,
    embedding_stored_type_predicate,
    exact_branch_predicate_sql,
)
from backend.modules.ontology.identity_resolution.entity_encoder_models import (
    require_entity_encoder_custody,
)
from backend.modules.ontology.identity_resolution.type_scope import (
    TypeCandidateScope,
    candidate_type_scope,
)

# Re-exported from the model so the column width and the validation width
# cannot drift; bump it in one place (the model + migration).
EMBEDDING_REFRESH_BATCH = 256
EmbedTexts = Callable[[list[str]], list[list[float]] | EmbeddingBatch]
logger = logging.getLogger(__name__)

_BINARY_COPY_HEADER = b"PGCOPY\n\xff\r\n\x00" + struct.pack(">ii", 0, 0)
_EMBEDDING_STAGE_TABLE = "lodge_entity_embedding_upsert_stage"


def _binary_embedding_copy_buffer(
    rows: Sequence[tuple[uuid.UUID, uuid.UUID, str, str, list[float], uuid.UUID | None]],
) -> io.BytesIO:
    """Encode embedding rows in PostgreSQL's binary COPY wire format."""

    buffer = io.BytesIO()
    buffer.write(_BINARY_COPY_HEADER)
    for row_id, entity_id, entity_type, rendered_hash, embedding, request_id in rows:
        fields = (
            row_id.bytes,
            entity_id.bytes,
            entity_type.encode("utf-8"),
            rendered_hash.encode("utf-8"),
            bytes(Vector(embedding).to_binary()),
            request_id.bytes if request_id else None,
        )
        buffer.write(struct.pack(">h", len(fields)))
        for field in fields:
            buffer.write(struct.pack(">i", -1 if field is None else len(field)))
            if field is not None:
                buffer.write(field)
    buffer.write(struct.pack(">h", -1))
    buffer.seek(0)
    return buffer


def _postgres_binary_upsert_embeddings(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    model_version: str,
    rows: Sequence[tuple[uuid.UUID, uuid.UUID, str, str, list[float], uuid.UUID | None]],
) -> bool:
    """Use binary COPY plus a set-based upsert on psycopg2/PostgreSQL."""

    if any(row[-1] is not None for row in rows):
        require_entity_encoder_custody(session)
    if session.get_bind().dialect.name != "postgresql":
        return False
    connection = session.connection().connection
    raw_connection = getattr(connection, "driver_connection", None)
    if raw_connection is None:
        raw_connection = getattr(connection, "connection", connection)
    if raw_connection is None or not hasattr(raw_connection, "cursor"):
        return False

    session.execute(
        text(
            f"""
            CREATE TEMP TABLE IF NOT EXISTS {_EMBEDDING_STAGE_TABLE} (
                id uuid NOT NULL,
                entity_id uuid NOT NULL,
                entity_type_name varchar(64) NOT NULL,
                rendered_hash varchar(64) NOT NULL,
                embedding vector({EMBEDDING_DIMENSION}) NOT NULL,
                inference_request_id uuid
            ) ON COMMIT PRESERVE ROWS
            """
        )
    )
    session.execute(text(f"TRUNCATE pg_temp.{_EMBEDDING_STAGE_TABLE}"))
    with raw_connection.cursor() as cursor:
        cursor.copy_expert(
            f"""
            COPY pg_temp.{_EMBEDDING_STAGE_TABLE}
                (id, entity_id, entity_type_name, rendered_hash, embedding, inference_request_id)
            FROM STDIN WITH (FORMAT binary)
            """,
            _binary_embedding_copy_buffer(rows),
        )
    session.execute(
        text(
            f"""
            INSERT INTO entity_embeddings (
                id,
                created_at,
                updated_at,
                tenant_id,
                project_id,
                project_branch_id,
                entity_id,
                entity_type_name,
                model_version,
                rendered_hash,
                embedding,
                inference_request_id
            )
            SELECT
                stage.id,
                now(),
                now(),
                CAST(:tenant_id AS uuid),
                CAST(:project_id AS uuid),
                CAST(:current_project_branch_id AS uuid),
                stage.entity_id,
                stage.entity_type_name,
                :model_version,
                stage.rendered_hash,
                stage.embedding,
                stage.inference_request_id
            FROM pg_temp.{_EMBEDDING_STAGE_TABLE} AS stage
            ON CONFLICT ON CONSTRAINT uq_entity_embeddings_entity_model
            DO UPDATE SET
                entity_type_name = EXCLUDED.entity_type_name,
                rendered_hash = EXCLUDED.rendered_hash,
                embedding = EXCLUDED.embedding,
                inference_request_id = EXCLUDED.inference_request_id,
                updated_at = now()
            """
        ),
        {
            "tenant_id": tenant_id,
            "project_id": project_id,
            "model_version": model_version,
            **branch_scope_sql_params(),
        },
    )
    return True


def refresh_entity_embeddings(
    session: Session,
    embed_texts: EmbedTexts,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    model_version: str,
    batch_size: int = EMBEDDING_REFRESH_BATCH,
    commit_per_batch: bool = False,
    prune_archived: bool = True,
    scope: TypeCandidateScope | None = None,
    on_batch: Callable[[dict[str, int]], None] | None = None,
    pool: CandidatePool | None = None,
) -> dict[str, int]:
    """Upsert embeddings for active entities whose rendering changed.

    ``pool`` (one side of a cross-project pass) supplies the type scope and
    limits the refresh to the records its initiator may read.

    Embeddings of archived/deleted entities are normally removed. Resolution
    fixpoint preflights retain them temporarily so the remote ANN index remains
    stable across merge-only cycles; the remote search masks retired rows.

    The scope is the comparable rigid family of ``entity_type_name`` (world
    stratum only), so a run's preflight embeds every in-family type and the ANN
    lane can later block a parish against an organization. Each entity is stored
    under its own type name, so wildcard and concrete-family runs reuse the same
    vector row and the family unions the per-type partitions coherently.
    """

    governed_inputs = model_version.startswith("model-asset-")
    if governed_inputs:
        require_entity_encoder_custody(session)
    if pool is not None:
        scope = pool.scope
    if scope is None:
        scope = candidate_type_scope(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            entity_type=entity_type_name,
        )
    if scope.is_empty:
        return {"entities": 0, "embedded": 0, "skipped": 0, "removed": 0}
    scope_params = scope.sql_params()

    deleted = 0
    if prune_archived:
        delete_result = session.execute(
            text(
                f"""
                DELETE FROM entity_embeddings ee
                WHERE ee.project_id = :project_id
                  AND {embedding_stored_type_predicate("ee")}
                  AND ee.model_version = :model_version
                  AND {exact_branch_predicate_sql("ee")}
                  AND NOT EXISTS (
                      SELECT 1 FROM entities e
                      WHERE e.id = ee.entity_id
                        AND e.archived_at IS NULL
                        AND {branch_resource_overlay_predicate_sql("e", resource_kind="entity")}
                  )
                """
            ),
            {
                "project_id": project_id,
                "model_version": model_version,
                **scope_params,
                **branch_scope_sql_params(),
            },
        )
        deleted = int(getattr(delete_result, "rowcount", 0) or 0)
    stats = {"entities": 0, "embedded": 0, "skipped": 0, "removed": deleted}
    progress_started = time.monotonic()
    next_progress_at = 10_000

    def report_progress(*, complete: bool = False) -> None:
        nonlocal next_progress_at
        # The caller-facing callback fires EVERY batch; only the log line below
        # is throttled to every 10k. A run's progress row is what a waiting
        # operator is staring at, so it cannot be on a 10k-entity cadence.
        if on_batch is not None:
            on_batch(dict(stats))
        if not complete and stats["entities"] < next_progress_at:
            return
        elapsed = max(time.monotonic() - progress_started, 0.001)
        logger.info(
            "entity embedding refresh progress project_id=%s model_version=%s "
            "entities=%d embedded=%d skipped=%d removed=%d entities_per_second=%.1f%s",
            project_id,
            model_version,
            stats["entities"],
            stats["embedded"],
            stats["skipped"],
            stats["removed"],
            stats["entities"] / elapsed,
            " complete" if complete else "",
        )
        next_progress_at = ((stats["entities"] // 10_000) + 1) * 10_000

    last_entity_id: uuid.UUID | None = None
    while True:
        query = (
            select(
                col(Entity.id),
                col(Entity.entity_type),
                col(Entity.canonical_name),
                col(Entity.aliases),
                col(Entity.properties),
                col(EntityEmbedding.rendered_hash),
                col(EntityEmbedding.inference_request_id),
                col(EntityEmbedding.entity_type_name).label("stored_entity_type_name"),
            )
            .outerjoin(
                EntityEmbedding,
                and_(
                    col(EntityEmbedding.entity_id) == col(Entity.id),
                    col(EntityEmbedding.model_version) == model_version,
                    exact_branch_scope_clause(EntityEmbedding),
                ),
            )
            .where(col(Entity.project_id) == project_id)
            .where(col(Entity.archived_at).is_(None))
            .where(branch_scope_clause(Entity))
            .order_by(col(Entity.id))
            .limit(batch_size)
        )
        if scope.all_world:
            if scope.excluded_non_world:
                query = query.where(col(Entity.entity_type).not_in(scope.excluded_non_world))
        else:
            query = query.where(col(Entity.entity_type).in_(scope.comparable))
        readable = pool.readable_clause("entities") if pool is not None else None
        if readable is not None:
            query = query.where(readable)
        if last_entity_id is not None:
            query = query.where(col(Entity.id) > last_entity_id)
        rows = session.execute(query).all()
        if not rows:
            break
        last_entity_id = rows[-1].id
        stats["entities"] += len(rows)
        pending: list[tuple[uuid.UUID, str, str, str]] = []
        source_refs: list[dict] = []
        repartitions: list[dict[str, object]] = []
        for row in rows:
            rendered, rendered_properties = render_entity_input(
                canonical_name=row.canonical_name,
                entity_type=row.entity_type,
                aliases=row.aliases,
                properties=row.properties,
            )
            rendered_hash = hashlib.sha256(rendered.encode("utf-8")).hexdigest()
            if row.rendered_hash == rendered_hash and (
                not governed_inputs or row.inference_request_id is not None
            ):
                if row.stored_entity_type_name != row.entity_type:
                    repartitions.append(
                        {
                            "entity_id": row.id,
                            "model_version": model_version,
                            "entity_type_name": row.entity_type,
                        }
                    )
                stats["skipped"] += 1
                continue
            pending.append((row.id, row.entity_type, rendered, rendered_hash))
            if governed_inputs:
                source_refs.append(
                    {
                        "asset_kind": "entity",
                        "asset_id": str(row.id),
                        "properties": rendered_properties,
                    }
                )
        if repartitions:
            session.execute(
                text(
                    "UPDATE entity_embeddings SET entity_type_name = :entity_type_name, "
                    "updated_at = now() WHERE entity_id = :entity_id "
                    "AND model_version = :model_version "
                    f"AND {exact_branch_predicate_sql('entity_embeddings')}"
                ),
                [{**row, **branch_scope_sql_params()} for row in repartitions],
            )
            if commit_per_batch:
                session.commit()
        if not pending:
            report_progress()
            continue
        result = embed_texts_adaptively(
            embed_texts,
            [rendered for _, _, rendered, _ in pending],
            source_refs=source_refs if governed_inputs else None,
        )
        if governed_inputs:
            if not isinstance(result, EmbeddingBatch):
                raise ValueError("Entity embedding results require exact inference receipts")
            vectors = result.vectors
            request_ids: list[uuid.UUID | None] = list(result.inference_request_ids)
        else:
            if isinstance(result, EmbeddingBatch):
                raise ValueError("Text-only embeddings must not inherit model inference receipts")
            vectors = result
            request_ids = [None] * len(vectors)
        if len(vectors) != len(pending):
            raise ValueError("embedding provider returned a mismatched batch size")
        now = utcnow()
        upserts: list[dict[str, object]] = []
        binary_rows: list[tuple[uuid.UUID, uuid.UUID, str, str, list[float], uuid.UUID | None]] = []
        for (entity_id, entity_type, _, rendered_hash), vector, request_id in zip(
            pending, vectors, request_ids, strict=True
        ):
            if len(vector) != EMBEDDING_DIMENSION:
                raise ValueError(f"embedding dimension {len(vector)} != {EMBEDDING_DIMENSION}")
            row_id = new_uuid()
            embedding = [float(value) for value in vector]
            upserts.append(
                {
                    "id": row_id,
                    "created_at": now,
                    "updated_at": now,
                    "tenant_id": tenant_id,
                    "project_id": project_id,
                    "project_branch_id": current_project_branch_id(),
                    "entity_id": entity_id,
                    "entity_type_name": entity_type,
                    "model_version": model_version,
                    "rendered_hash": rendered_hash,
                    "embedding": embedding,
                    "inference_request_id": request_id,
                }
            )
            binary_rows.append(
                (row_id, entity_id, entity_type, rendered_hash, embedding, request_id)
            )
        copied = _postgres_binary_upsert_embeddings(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            model_version=model_version,
            rows=binary_rows,
        )
        if not copied:
            upsert = pg_insert(EntityEmbedding).values(upserts)
            session.execute(
                upsert.on_conflict_do_update(
                    constraint="uq_entity_embeddings_entity_model",
                    set_={
                        "entity_type_name": upsert.excluded.entity_type_name,
                        "rendered_hash": upsert.excluded.rendered_hash,
                        "embedding": upsert.excluded.embedding,
                        "inference_request_id": upsert.excluded.inference_request_id,
                        "updated_at": now,
                    },
                )
            )
        stats["embedded"] += len(upserts)
        if commit_per_batch:
            # Long refreshes opt in: a killed run keeps every completed
            # batch (resume skips them by rendered-text hash).
            session.commit()
        report_progress()
    report_progress(complete=True)
    return stats
