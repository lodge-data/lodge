"""Response schemas for the private founder web-corpus control plane."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel


class CountBucket(BaseModel):
    key: str
    count: int


class TopHost(BaseModel):
    host: str
    count: int
    average_score: Optional[float] = None


class CorpusSummary(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    project_name: str
    name: str
    description: Optional[str]
    status: str
    created_at: datetime
    updated_at: datetime
    profile_count: int
    run_count: int
    frontier_urls: int
    successful_fetches: int
    failed_fetches: int
    fetched_host_count: int
    classifications: int
    materialized_documents: int
    materialized_datatables: int
    available_datatables: int
    missing_datatable_storage: int
    queued_urls: int
    top_host_successful_fetch_share: float
    latest_run_at: Optional[datetime]


class CampaignProfileOut(BaseModel):
    id: uuid.UUID
    name: str
    vertical: str
    status: str
    classifier_key: str
    classifier_version: str
    profile_hash: str
    focus_terms: list[str]
    negative_terms: list[str]
    label_terms: dict[str, list[str]]
    thresholds: dict[str, Any]
    crawl_config: dict[str, Any]
    sync_config: dict[str, Any]
    updated_at: datetime


class RunRow(BaseModel):
    id: uuid.UUID
    status: str
    started_at: datetime
    completed_at: Optional[datetime]
    fetched_count: int
    failed_count: int
    skipped_count: int
    discovered_count: int
    queued_count: int
    max_pages: int
    max_depth: Optional[int]
    error_text: Optional[str]


class FetchRow(BaseModel):
    id: uuid.UUID
    status: str
    status_code: Optional[int]
    title: Optional[str]
    requested_url: str
    final_url: Optional[str]
    content_type: Optional[str]
    content_length: int
    extracted_text_chars: int
    quality_score: Optional[float]
    discovered_link_count: int
    fetched_at: datetime
    error_text: Optional[str]


class ClassificationRow(BaseModel):
    id: uuid.UUID
    fetch_id: uuid.UUID
    title: Optional[str]
    url: str
    vertical: str
    classifier_key: str
    classifier_version: str
    action: str
    confidence: float
    relevance_score: float
    document_score: float
    table_score: float
    noise_score: float
    labels: list[str]
    reasons: list[str]
    classified_at: datetime


class MaterializedDocumentRow(BaseModel):
    mapping_id: uuid.UUID
    document_id: Optional[uuid.UUID]
    title: Optional[str]
    source_url: str
    quality_score: Optional[float]
    status: str
    materialized_at: Optional[datetime]
    project_id: uuid.UUID


class MaterializedTableRow(BaseModel):
    mapping_id: uuid.UUID
    datatable_id: Optional[uuid.UUID]
    display_name: Optional[str]
    source_url: str
    row_count: int
    column_count: int
    quality_score: Optional[float]
    status: str
    storage_status: str
    storage_error: Optional[str]
    materialized_at: Optional[datetime]
    project_id: uuid.UUID


class CorpusReportOut(BaseModel):
    totals: dict[str, int]
    frontier_status_counts: dict[str, int]
    fetch_status_counts: dict[str, int]
    classification_action_counts: dict[str, int]
    materialized_documents: int
    materialized_datatables: int
    fetched_host_count: int
    top_host_successful_fetch_share: float
    top_fetched_hosts: list[dict[str, int | str]]
    review_metrics: dict[str, Any]
    canonical_summary: dict[str, Any]
    quality_summary: dict[str, Any]


class CorpusDetail(BaseModel):
    summary: CorpusSummary
    default_crawl_config: dict[str, Any]
    profiles: list[CampaignProfileOut]
    report: CorpusReportOut
    frontier_status_counts: list[CountBucket]
    fetch_status_counts: list[CountBucket]
    classification_action_counts: list[CountBucket]
    top_queued_hosts: list[TopHost]
    recent_runs: list[RunRow]
    recent_fetches: list[FetchRow]
    recent_classifications: list[ClassificationRow]
    materialized_documents: list[MaterializedDocumentRow]
    materialized_datatables: list[MaterializedTableRow]


class CorpusListResponse(BaseModel):
    items: list[CorpusSummary]
    total: int
