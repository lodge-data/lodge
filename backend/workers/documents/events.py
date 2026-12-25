"""Document materialization event helpers for ingestion workers."""

import logging
import uuid
from collections.abc import Callable

from sqlmodel import Session

logger = logging.getLogger(__name__)


def announce_documents_ingested(
    *,
    session_factory: Callable[[], Session],
    project_id: uuid.UUID,
    started_by: uuid.UUID | None = None,
    document_ids: list[uuid.UUID] | None = None,
    ingestion_job_id: uuid.UUID | None = None,
    connector_id: uuid.UUID | None = None,
) -> None:
    """Publish chunk materialization events for newly ingested documents."""

    from backend.modules.asset_graph.assets.document_chunks import (
        DOCUMENTS_PARTITION_SPEC,
    )
    from backend.modules.asset_graph.core.dynamic_partitions import add_partition_key
    from backend.modules.assets.types import AssetKind
    from backend.modules.events import build_domain_event, publish_and_persist
    from backend.modules.lineage.materialization_contract import (
        build_materialization_event_payload,
    )

    if document_ids is not None and len(document_ids) == 0:
        return
    if document_ids is None:
        logger.warning(
            "_announce_documents_ingested called with document_ids=None "
            "for project %s; skipping (use admin Materialize for batch)",
            project_id,
        )
        return

    with session_factory() as session:
        from backend.models.projects.projects import Project

        project = session.get(Project, project_id)
        if project is None:
            logger.warning("Project %s not found, skipping announce", project_id)
            return
        if started_by is None:
            started_by = project.owner_id

        announced = 0
        for doc_id in document_ids:
            payload_base = {"source": "ingestion_pipeline"}
            if ingestion_job_id is not None:
                payload_base["ingestion_job_id"] = str(ingestion_job_id)
            if connector_id is not None:
                payload_base["connector_id"] = str(connector_id)
            # SAVEPOINT per document isolates a failed event write so sibling
            # documents can still announce and the outer commit remains usable.
            try:
                with session.begin_nested():
                    add_partition_key(session, DOCUMENTS_PARTITION_SPEC, str(doc_id))
                    publish_and_persist(
                        session,
                        build_domain_event(
                            actor_id=started_by,
                            verb="document.chunks.materialized",
                            asset_kind="document",
                            asset_id=doc_id,
                            project_id=project_id,
                            tenant_id=project.tenant_id,
                            payload=build_materialization_event_payload(
                                base=payload_base,
                                producer_kind="ingestion_pipeline",
                                producer_id=ingestion_job_id,
                                materialization_role="document_chunks",
                                target_asset_kind=AssetKind.DOCUMENT,
                                target_asset_id=doc_id,
                                target_mode="commit_existing",
                            ),
                        ),
                    )
                announced += 1
            except Exception:
                logger.exception(
                    "Failed to announce document.chunks.materialized for %s",
                    doc_id,
                )
        session.commit()

    logger.info(
        "Announced document.chunks.materialized for %d/%d doc(s) in project %s",
        announced,
        len(document_ids),
        project_id,
    )
