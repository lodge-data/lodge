"""Private Lodge founder control plane for the web corpus lake."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.api.deps import get_session
from backend.api.foundry_web_corpus.schemas import (
    CampaignProfileOut,
    ClassificationRow,
    CorpusDetail,
    CorpusListResponse,
    CorpusReportOut,
    CorpusSummary,
    CountBucket,
    FetchRow,
    MaterializedDocumentRow,
    MaterializedTableRow,
    RunRow,
    TopHost,
)
from backend.api.foundry_web_corpus.storage import (
    datatable_storage_counts,
    table_storage_status,
)
from backend.core.auth.base import AuthUser
from backend.core.enterprise_hooks import get_foundry_operator_dependency
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.transactions import DataTableTransaction
from backend.models.web_corpus import (
    WebCorpus,
    WebCorpusClassification,
    WebCorpusDataTable,
    WebCorpusDocument,
    WebCrawlFetch,
    WebCrawlRun,
    WebCrawlUrl,
)
from backend.models.web_corpus.campaigns import WebCorpusCampaignProfile
from backend.modules.web_corpus.reporting import build_web_corpus_report

require_foundry_operator = get_foundry_operator_dependency()
router = APIRouter(prefix="/foundry/web-corpora", tags=["foundry", "web-corpus"])

_DEFAULT_LIMIT = 25
_MAX_LIMIT = 100


@router.get("", response_model=CorpusListResponse)
def list_web_corpora(
    limit: int = Query(default=_DEFAULT_LIMIT, ge=1, le=_MAX_LIMIT),
    _operator: AuthUser = Depends(require_foundry_operator),
) -> CorpusListResponse:
    with get_session() as session:
        corpora = session.exec(
            select(WebCorpus).order_by(col(WebCorpus.updated_at).desc()).limit(limit)
        ).all()
        total = int(session.scalar(select(func.count()).select_from(WebCorpus)) or 0)
        return CorpusListResponse(
            items=[_summary(session, corpus) for corpus in corpora],
            total=total,
        )


@router.get("/{corpus_id}", response_model=CorpusDetail)
def get_web_corpus(
    corpus_id: uuid.UUID,
    _operator: AuthUser = Depends(require_foundry_operator),
) -> CorpusDetail:
    with get_session() as session:
        corpus = session.get(WebCorpus, corpus_id)
        if corpus is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Corpus not found")
        profile = session.exec(
            select(WebCorpusCampaignProfile)
            .where(WebCorpusCampaignProfile.corpus_id == corpus.id)
            .where(WebCorpusCampaignProfile.status == "active")
            .order_by(col(WebCorpusCampaignProfile.updated_at).desc())
            .limit(1)
        ).first()
        report = build_web_corpus_report(
            session=session,
            corpus_id=corpus.id,
            profile=profile,
            top_host_limit=20,
        ).as_dict()
        return CorpusDetail(
            summary=_summary(session, corpus),
            default_crawl_config=dict(corpus.default_crawl_config or {}),
            profiles=_profiles(session, corpus.id),
            report=CorpusReportOut(**_report_payload(report)),
            frontier_status_counts=_status_counts(
                session, WebCrawlUrl.status, WebCrawlUrl.corpus_id, corpus.id
            ),
            fetch_status_counts=_status_counts(
                session, WebCrawlFetch.status, WebCrawlFetch.corpus_id, corpus.id
            ),
            classification_action_counts=_action_counts(session, corpus.id, profile),
            top_queued_hosts=_top_queued_hosts(session, corpus.id),
            recent_runs=_recent_runs(session, corpus.id),
            recent_fetches=_recent_fetches(session, corpus.id),
            recent_classifications=_recent_classifications(session, corpus.id, profile),
            materialized_documents=_materialized_documents(session, corpus.id),
            materialized_datatables=_materialized_datatables(session, corpus.id),
        )


def _summary(session: Session, corpus: WebCorpus) -> CorpusSummary:
    project = session.get(Project, corpus.project_id)
    fetch_counts = _counts_by(session, WebCrawlFetch.status, WebCrawlFetch.corpus_id, corpus.id)
    frontier_counts = _counts_by(session, WebCrawlUrl.status, WebCrawlUrl.corpus_id, corpus.id)
    datatable_storage = datatable_storage_counts(session, corpus.id)
    successful_fetches = fetch_counts.get("success", 0)
    top_host_fetches = session.exec(
        select(WebCrawlUrl.host, func.count())
        .join(WebCrawlFetch, col(WebCrawlFetch.url_id) == col(WebCrawlUrl.id))
        .where(WebCrawlFetch.corpus_id == corpus.id)
        .where(WebCrawlFetch.status == "success")
        .group_by(WebCrawlUrl.host)
        .order_by(func.count().desc())
        .limit(1)
    ).first()
    latest_run_at = session.scalar(
        select(func.max(WebCrawlRun.started_at)).where(WebCrawlRun.corpus_id == corpus.id)
    )
    return CorpusSummary(
        id=corpus.id,
        project_id=corpus.project_id,
        project_name=project.name if project else "Unknown project",
        name=corpus.name,
        description=corpus.description,
        status=corpus.status,
        created_at=corpus.created_at,
        updated_at=corpus.updated_at,
        profile_count=_count(session, WebCorpusCampaignProfile, corpus.id),
        run_count=_count(session, WebCrawlRun, corpus.id),
        frontier_urls=sum(frontier_counts.values()),
        successful_fetches=successful_fetches,
        failed_fetches=fetch_counts.get("failed", 0),
        fetched_host_count=_fetched_host_count(session, corpus.id),
        classifications=_count(session, WebCorpusClassification, corpus.id),
        materialized_documents=_materialized_document_count(session, corpus.id),
        materialized_datatables=_materialized_table_count(session, corpus.id),
        available_datatables=datatable_storage["available"],
        missing_datatable_storage=datatable_storage["missing"],
        queued_urls=frontier_counts.get("queued", 0),
        top_host_successful_fetch_share=(
            int(top_host_fetches[1]) / successful_fetches
            if top_host_fetches and successful_fetches
            else 0.0
        ),
        latest_run_at=latest_run_at,
    )


def _profiles(session: Session, corpus_id: uuid.UUID) -> list[CampaignProfileOut]:
    rows = session.exec(
        select(WebCorpusCampaignProfile)
        .where(WebCorpusCampaignProfile.corpus_id == corpus_id)
        .order_by(col(WebCorpusCampaignProfile.updated_at).desc())
    ).all()
    return [
        CampaignProfileOut(
            id=row.id,
            name=row.name,
            vertical=row.vertical,
            status=row.status,
            classifier_key=row.classifier_key,
            classifier_version=row.classifier_version,
            profile_hash=row.profile_hash,
            focus_terms=list(row.focus_terms_json or []),
            negative_terms=list(row.negative_terms_json or []),
            label_terms=dict(row.label_terms_json or {}),
            thresholds=dict(row.thresholds_json or {}),
            crawl_config=dict(row.crawl_config_json or {}),
            sync_config=dict(row.sync_config_json or {}),
            updated_at=row.updated_at,
        )
        for row in rows
    ]


def _report_payload(report: dict[str, Any]) -> dict[str, Any]:
    return {
        "totals": dict(report.get("totals") or {}),
        "frontier_status_counts": dict(report.get("frontier_status_counts") or {}),
        "fetch_status_counts": dict(report.get("fetch_status_counts") or {}),
        "classification_action_counts": dict(report.get("classification_action_counts") or {}),
        "materialized_documents": int(report.get("materialized_documents") or 0),
        "materialized_datatables": int(report.get("materialized_datatables") or 0),
        "fetched_host_count": int(report.get("fetched_host_count") or 0),
        "top_host_successful_fetch_share": float(
            report.get("top_host_successful_fetch_share") or 0
        ),
        "top_fetched_hosts": list(report.get("top_fetched_hosts") or []),
        "review_metrics": dict(report.get("review_metrics") or {}),
        "canonical_summary": dict(report.get("canonical_summary") or {}),
        "quality_summary": dict(report.get("quality_summary") or {}),
    }


def _status_counts(
    session: Session,
    key_column,
    corpus_column,
    corpus_id: uuid.UUID,
) -> list[CountBucket]:
    return [
        CountBucket(key=str(key), count=int(count))
        for key, count in session.exec(
            select(key_column, func.count())
            .where(corpus_column == corpus_id)
            .group_by(key_column)
            .order_by(key_column)
        ).all()
    ]


def _action_counts(
    session: Session,
    corpus_id: uuid.UUID,
    profile: WebCorpusCampaignProfile | None,
) -> list[CountBucket]:
    statement = (
        select(WebCorpusClassification.action, func.count())
        .where(WebCorpusClassification.corpus_id == corpus_id)
        .group_by(WebCorpusClassification.action)
        .order_by(WebCorpusClassification.action)
    )
    if profile is not None:
        statement = statement.where(WebCorpusClassification.vertical == profile.vertical)
        statement = statement.where(
            WebCorpusClassification.classifier_key == profile.classifier_key
        )
        statement = statement.where(
            WebCorpusClassification.classifier_version == profile.classifier_version
        )
    return [CountBucket(key=str(key), count=int(count)) for key, count in session.exec(statement)]


def _top_queued_hosts(session: Session, corpus_id: uuid.UUID) -> list[TopHost]:
    rows = session.exec(
        select(WebCrawlUrl.host, func.count(), func.avg(WebCrawlUrl.frontier_score))
        .where(WebCrawlUrl.corpus_id == corpus_id)
        .where(WebCrawlUrl.status == "queued")
        .group_by(WebCrawlUrl.host)
        .order_by(func.count().desc(), WebCrawlUrl.host)
        .limit(20)
    ).all()
    return [
        TopHost(host=str(host), count=int(count), average_score=round(float(avg or 0), 4))
        for host, count, avg in rows
    ]


def _recent_runs(session: Session, corpus_id: uuid.UUID) -> list[RunRow]:
    rows = session.exec(
        select(WebCrawlRun)
        .where(WebCrawlRun.corpus_id == corpus_id)
        .order_by(col(WebCrawlRun.started_at).desc())
        .limit(10)
    ).all()
    return [
        RunRow(
            id=row.id,
            status=row.status,
            started_at=row.started_at,
            completed_at=row.completed_at,
            fetched_count=row.fetched_count,
            failed_count=row.failed_count,
            skipped_count=row.skipped_count,
            discovered_count=row.discovered_count,
            queued_count=row.queued_count,
            max_pages=row.max_pages,
            max_depth=row.max_depth,
            error_text=row.error_text,
        )
        for row in rows
    ]


def _recent_fetches(session: Session, corpus_id: uuid.UUID) -> list[FetchRow]:
    rows = session.exec(
        select(WebCrawlFetch)
        .where(WebCrawlFetch.corpus_id == corpus_id)
        .order_by(col(WebCrawlFetch.fetched_at).desc())
        .limit(30)
    ).all()
    return [
        FetchRow(
            id=row.id,
            status=row.status,
            status_code=row.status_code,
            title=row.title,
            requested_url=row.requested_url,
            final_url=row.final_url,
            content_type=row.content_type,
            content_length=row.content_length,
            extracted_text_chars=row.extracted_text_chars,
            quality_score=row.quality_score,
            discovered_link_count=row.discovered_link_count,
            fetched_at=row.fetched_at,
            error_text=row.error_text,
        )
        for row in rows
    ]


def _recent_classifications(
    session: Session,
    corpus_id: uuid.UUID,
    profile: WebCorpusCampaignProfile | None,
) -> list[ClassificationRow]:
    statement = (
        select(WebCorpusClassification, WebCrawlFetch)
        .join(WebCrawlFetch, col(WebCorpusClassification.fetch_id) == col(WebCrawlFetch.id))
        .where(WebCorpusClassification.corpus_id == corpus_id)
        .order_by(col(WebCorpusClassification.classified_at).desc())
        .limit(40)
    )
    if profile is not None:
        statement = statement.where(WebCorpusClassification.vertical == profile.vertical)
        statement = statement.where(
            WebCorpusClassification.classifier_key == profile.classifier_key
        )
        statement = statement.where(
            WebCorpusClassification.classifier_version == profile.classifier_version
        )
    return [
        ClassificationRow(
            id=row.id,
            fetch_id=fetch.id,
            title=fetch.title,
            url=fetch.final_url or fetch.requested_url,
            vertical=row.vertical,
            classifier_key=row.classifier_key,
            classifier_version=row.classifier_version,
            action=row.action,
            confidence=row.confidence,
            relevance_score=row.relevance_score,
            document_score=row.document_score,
            table_score=row.table_score,
            noise_score=row.noise_score,
            labels=list(row.labels_json or []),
            reasons=list(row.reasons_json or []),
            classified_at=row.classified_at,
        )
        for row, fetch in session.exec(statement).all()
    ]


def _materialized_documents(
    session: Session,
    corpus_id: uuid.UUID,
) -> list[MaterializedDocumentRow]:
    rows = session.exec(
        select(WebCorpusDocument, Document)
        .outerjoin(Document, col(WebCorpusDocument.document_id) == col(Document.id))
        .where(WebCorpusDocument.corpus_id == corpus_id)
        .order_by(col(WebCorpusDocument.materialized_at).desc().nulls_last())
        .limit(30)
    ).all()
    return [
        MaterializedDocumentRow(
            mapping_id=row.id,
            document_id=row.document_id,
            title=document.title if document else None,
            source_url=row.source_url,
            quality_score=row.quality_score,
            status=row.status,
            materialized_at=row.materialized_at,
            project_id=row.project_id,
        )
        for row, document in rows
    ]


def _materialized_datatables(session: Session, corpus_id: uuid.UUID) -> list[MaterializedTableRow]:
    rows = session.exec(
        select(WebCorpusDataTable, DataTable, DataTableTransaction)
        .outerjoin(DataTable, col(WebCorpusDataTable.datatable_id) == col(DataTable.id))
        .outerjoin(
            DataTableTransaction,
            col(DataTable.live_transaction_id) == col(DataTableTransaction.id),
        )
        .where(WebCorpusDataTable.corpus_id == corpus_id)
        .order_by(col(WebCorpusDataTable.materialized_at).desc().nulls_last())
        .limit(30)
    ).all()
    storage_states = {
        row.id: table_storage_status(session, table, transaction)
        for row, table, transaction in rows
    }
    return [
        MaterializedTableRow(
            mapping_id=row.id,
            datatable_id=row.datatable_id,
            display_name=table.display_name if table else None,
            source_url=row.source_url,
            row_count=row.row_count,
            column_count=row.column_count,
            quality_score=row.quality_score,
            status=row.status,
            # One call per row — the status/error pair comes from a single
            # object-storage walk, so computing it twice doubled the stats.
            storage_status=storage_states[row.id][0],
            storage_error=storage_states[row.id][1],
            materialized_at=row.materialized_at,
            project_id=row.project_id,
        )
        for row, table, transaction in rows
    ]


def _counts_by(session: Session, key_column, corpus_column, corpus_id: uuid.UUID) -> dict[str, int]:
    return {
        str(key): int(count)
        for key, count in session.exec(
            select(key_column, func.count())
            .where(corpus_column == corpus_id)
            .group_by(key_column)
        ).all()
    }


def _count(session: Session, model, corpus_id: uuid.UUID) -> int:
    statement = select(func.count()).select_from(model).where(model.corpus_id == corpus_id)
    return int(session.scalar(statement) or 0)


def _materialized_document_count(session: Session, corpus_id: uuid.UUID) -> int:
    return int(
        session.scalar(
            select(func.count())
            .select_from(WebCorpusDocument)
            .where(WebCorpusDocument.corpus_id == corpus_id)
            .where(WebCorpusDocument.status == "materialized")
        )
        or 0
    )


def _materialized_table_count(session: Session, corpus_id: uuid.UUID) -> int:
    return int(
        session.scalar(
            select(func.count())
            .select_from(WebCorpusDataTable)
            .where(WebCorpusDataTable.corpus_id == corpus_id)
            .where(WebCorpusDataTable.status == "materialized")
        )
        or 0
    )


def _fetched_host_count(session: Session, corpus_id: uuid.UUID) -> int:
    return int(
        session.scalar(
            select(func.count(func.distinct(WebCrawlUrl.host)))
            .join(WebCrawlFetch, col(WebCrawlFetch.url_id) == col(WebCrawlUrl.id))
            .where(WebCrawlFetch.corpus_id == corpus_id)
            .where(WebCrawlFetch.status == "success")
        )
        or 0
    )
