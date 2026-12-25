"""End-to-end campaign workflow orchestration for private web corpus runs."""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

import httpx
from sqlmodel import Session

from backend.models.web_corpus.campaigns import WebCorpusCampaignProfile
from backend.modules.object_storage.base import ObjectStorageBackend
from backend.modules.web_corpus.campaign_profile import (
    classification_config_from_profile,
    document_sync_config_from_profile,
    table_sync_config_from_profile,
)
from backend.modules.web_corpus.classifier import (
    WebCorpusClassificationResult,
    sync_corpus_classifications,
)
from backend.modules.web_corpus.config import CrawlConfig, CrawlResult
from backend.modules.web_corpus.crawler import WebCrawler
from backend.modules.web_corpus.review import (
    ReviewExportConfig,
    ReviewExportResult,
    export_classification_review_sample,
)
from backend.modules.web_corpus.seed_lineage import normalized_seed_inputs
from backend.modules.web_corpus.sync import WebCorpusSyncResult, sync_corpus_documents
from backend.modules.web_corpus.table_sync import WebCorpusTableSyncResult, sync_corpus_tables

SeedInput = str | dict[str, Any]

_StepResult = (
    CrawlResult
    | WebCorpusClassificationResult
    | ReviewExportResult
    | WebCorpusSyncResult
    | WebCorpusTableSyncResult
)


@dataclass(frozen=True)
class CampaignWorkflowConfig:
    seed_urls: tuple[SeedInput, ...] = ()
    crawl_config: CrawlConfig | None = None
    run_id: uuid.UUID | None = None
    classify_limit: int = 0
    review_output_path: Path | None = None
    review_limit: int = 200
    review_random_sample: bool = False
    review_sample_strategy: str = "lowest_confidence"
    document_limit: int = 0
    table_limit: int = 0
    force_refresh_classification: bool = False
    refresh_table_extraction: bool = True

    def normalized(self) -> "CampaignWorkflowConfig":
        if self.classify_limit < 0:
            raise ValueError("classify_limit must be >= 0")
        if self.review_limit < 1:
            raise ValueError("review_limit must be >= 1")
        if self.document_limit < 0:
            raise ValueError("document_limit must be >= 0")
        if self.table_limit < 0:
            raise ValueError("table_limit must be >= 0")
        return replace(
            self,
            seed_urls=normalized_seed_inputs(self.seed_urls),
            crawl_config=self.crawl_config.normalized() if self.crawl_config else None,
        )


@dataclass(frozen=True)
class CampaignWorkflowResult:
    corpus_id: uuid.UUID
    profile_id: uuid.UUID
    run_id: uuid.UUID | None = None
    crawl: CrawlResult | None = None
    classification: WebCorpusClassificationResult | None = None
    review_export: ReviewExportResult | None = None
    document_sync: WebCorpusSyncResult | None = None
    table_sync: WebCorpusTableSyncResult | None = None
    steps: tuple[str, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, object]:
        return {
            "corpus_id": str(self.corpus_id),
            "profile_id": str(self.profile_id),
            "run_id": str(self.run_id) if self.run_id else None,
            "steps": list(self.steps),
            "crawl": _result_dict(self.crawl),
            "classification": _result_dict(self.classification),
            "review_export": _result_dict(self.review_export),
            "document_sync": _result_dict(self.document_sync),
            "table_sync": _result_dict(self.table_sync),
        }


def run_campaign_workflow(
    *,
    session: Session,
    storage: ObjectStorageBackend,
    client: httpx.Client | None,
    corpus_id: uuid.UUID,
    profile: WebCorpusCampaignProfile,
    config: CampaignWorkflowConfig,
) -> CampaignWorkflowResult:
    workflow = config.normalized()
    steps: list[str] = []
    run_id = workflow.run_id
    crawl_result: CrawlResult | None = None
    classification_result: WebCorpusClassificationResult | None = None
    review_result: ReviewExportResult | None = None
    document_result: WebCorpusSyncResult | None = None
    table_result: WebCorpusTableSyncResult | None = None

    if workflow.crawl_config is not None:
        if client is None:
            raise ValueError("client is required when crawl_config is set")
        crawl_config = _profile_crawl_config(profile, workflow.crawl_config)
        crawl_result = WebCrawler(
            session=session,
            storage=storage,
            client=client,
            config=crawl_config,
        ).run(corpus_id=corpus_id, seed_urls=list(workflow.seed_urls) or None)
        run_id = crawl_result.run_id
        steps.append("crawl")

    if workflow.classify_limit:
        classification_result = sync_corpus_classifications(
            session=session,
            storage=storage,
            corpus_id=corpus_id,
            config=classification_config_from_profile(
                profile,
                limit=workflow.classify_limit,
                run_id=run_id,
                random_sample=workflow.review_random_sample,
                force_refresh=workflow.force_refresh_classification,
            ),
        )
        steps.append("classify")

    if workflow.review_output_path is not None:
        review_result = export_classification_review_sample(
            session=session,
            storage=storage,
            config=ReviewExportConfig(
                corpus_id=corpus_id,
                output_path=workflow.review_output_path,
                vertical=profile.vertical,
                classifier_key=profile.classifier_key,
                classifier_version=profile.classifier_version,
                limit=workflow.review_limit,
                random_sample=workflow.review_random_sample,
                sample_strategy=workflow.review_sample_strategy,
            ),
        )
        steps.append("review_export")

    if workflow.document_limit:
        document_result = sync_corpus_documents(
            session=session,
            storage=storage,
            corpus_id=corpus_id,
            config=document_sync_config_from_profile(
                profile, limit=workflow.document_limit, run_id=run_id
            ),
        )
        steps.append("document_sync")

    if workflow.table_limit:
        table_result = sync_corpus_tables(
            session=session,
            storage=storage,
            corpus_id=corpus_id,
            config=table_sync_config_from_profile(
                profile,
                limit=workflow.table_limit,
                run_id=run_id,
                refresh_extraction=workflow.refresh_table_extraction,
            ),
        )
        steps.append("table_sync")

    return CampaignWorkflowResult(
        corpus_id=corpus_id,
        profile_id=profile.id,
        run_id=run_id,
        crawl=crawl_result,
        classification=classification_result,
        review_export=review_result,
        document_sync=document_result,
        table_sync=table_result,
        steps=tuple(steps),
    )


def _profile_crawl_config(
    profile: WebCorpusCampaignProfile,
    config: CrawlConfig,
) -> CrawlConfig:
    crawl = dict(profile.crawl_config_json or {})
    default = CrawlConfig()
    max_depth = config.max_depth
    profile_max_depth = _optional_int(crawl, "max_depth")
    if max_depth is None and profile_max_depth is not None:
        max_depth = profile_max_depth

    same_host_only = config.same_host_only
    if config.same_host_only == default.same_host_only:
        profile_same_host = _optional_bool(crawl, "same_host_only")
        profile_allow_external = _optional_bool(crawl, "allow_external_hosts")
        if profile_same_host is not None:
            same_host_only = profile_same_host
        elif profile_allow_external is not None:
            same_host_only = not profile_allow_external

    return replace(
        config,
        frontier_quality_terms=(config.frontier_quality_terms or tuple(profile.focus_terms_json)),
        max_depth=max_depth,
        max_links_per_page=(
            _int_setting(crawl, "max_links_per_page", config.max_links_per_page)
            if config.max_links_per_page == default.max_links_per_page
            else config.max_links_per_page
        ),
        frontier_candidate_batch_size=(
            _int_setting(
                crawl,
                "frontier_candidate_batch_size",
                config.frontier_candidate_batch_size,
            )
            if config.frontier_candidate_batch_size == default.frontier_candidate_batch_size
            else config.frontier_candidate_batch_size
        ),
        frontier_max_requests_per_host_batch=(
            _int_setting(
                crawl,
                "frontier_max_requests_per_host_batch",
                config.frontier_max_requests_per_host_batch,
            )
            if config.frontier_max_requests_per_host_batch
            == default.frontier_max_requests_per_host_batch
            else config.frontier_max_requests_per_host_batch
        ),
        frontier_max_requests_per_source_family_batch=(
            _int_setting(
                crawl,
                "frontier_max_requests_per_source_family_batch",
                config.frontier_max_requests_per_source_family_batch,
            )
            if config.frontier_max_requests_per_source_family_batch
            == default.frontier_max_requests_per_source_family_batch
            else config.frontier_max_requests_per_source_family_batch
        ),
        frontier_page_class_batch_limits=(
            _dict_int_setting(
                crawl,
                "frontier_page_class_batch_limits",
                config.frontier_page_class_batch_limits,
            )
            if config.frontier_page_class_batch_limits
            == default.frontier_page_class_batch_limits
            else config.frontier_page_class_batch_limits
        ),
        min_frontier_score=(
            _float_setting(crawl, "min_frontier_score", config.min_frontier_score)
            if config.min_frontier_score == default.min_frontier_score
            else config.min_frontier_score
        ),
        adaptive_host_backoff_enabled=(
            _bool_setting(
                crawl,
                "adaptive_host_backoff_enabled",
                config.adaptive_host_backoff_enabled,
            )
            if config.adaptive_host_backoff_enabled == default.adaptive_host_backoff_enabled
            else config.adaptive_host_backoff_enabled
        ),
        host_rate_limit_backoff_seconds=(
            _float_setting(
                crawl,
                "host_rate_limit_backoff_seconds",
                config.host_rate_limit_backoff_seconds,
            )
            if config.host_rate_limit_backoff_seconds == default.host_rate_limit_backoff_seconds
            else config.host_rate_limit_backoff_seconds
        ),
        host_error_backoff_threshold=(
            _int_setting(
                crawl,
                "host_error_backoff_threshold",
                config.host_error_backoff_threshold,
            )
            if config.host_error_backoff_threshold == default.host_error_backoff_threshold
            else config.host_error_backoff_threshold
        ),
        host_error_backoff_seconds=(
            _float_setting(crawl, "host_error_backoff_seconds", config.host_error_backoff_seconds)
            if config.host_error_backoff_seconds == default.host_error_backoff_seconds
            else config.host_error_backoff_seconds
        ),
        host_error_backoff_max_seconds=(
            _float_setting(
                crawl,
                "host_error_backoff_max_seconds",
                config.host_error_backoff_max_seconds,
            )
            if config.host_error_backoff_max_seconds == default.host_error_backoff_max_seconds
            else config.host_error_backoff_max_seconds
        ),
        same_host_only=same_host_only,
    ).normalized()


def _optional_int(payload: dict[str, Any], key: str) -> int | None:
    if key not in payload or payload[key] is None:
        return None
    return int(payload[key])


def _int_setting(payload: dict[str, Any], key: str, default: int) -> int:
    return int(payload.get(key, default))


def _dict_int_setting(payload: dict[str, Any], key: str, default: dict[str, int]) -> dict[str, int]:
    value = payload.get(key)
    if not isinstance(value, dict):
        return dict(default)
    return {str(name): int(limit) for name, limit in value.items()}


def _float_setting(payload: dict[str, Any], key: str, default: float) -> float:
    return float(payload.get(key, default))


def _bool_setting(payload: dict[str, Any], key: str, default: bool) -> bool:
    return bool(payload.get(key, default))


def _optional_bool(payload: dict[str, Any], key: str) -> bool | None:
    if key not in payload or payload[key] is None:
        return None
    return bool(payload[key])


def _result_dict(result: _StepResult | None) -> dict[str, object] | None:
    if result is None:
        return None
    return asdict(result)


__all__ = [
    "CampaignWorkflowConfig",
    "CampaignWorkflowResult",
    "SeedInput",
    "run_campaign_workflow",
]
