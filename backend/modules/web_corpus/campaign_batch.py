"""Multi-batch campaign orchestration for large web corpus crawls."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import httpx
from sqlmodel import Session

from backend.models.web_corpus.campaigns import WebCorpusCampaignProfile
from backend.modules.object_storage.base import ObjectStorageBackend
from backend.modules.web_corpus.campaign_run import (
    CampaignWorkflowConfig,
    CampaignWorkflowResult,
    SeedInput,
    run_campaign_workflow,
)
from backend.modules.web_corpus.config import CrawlConfig
from backend.modules.web_corpus.reporting import WebCorpusReport, build_web_corpus_report
from backend.modules.web_corpus.seed_lineage import normalized_seed_inputs


@dataclass(frozen=True)
class CampaignBatchConfig:
    seed_urls: tuple[SeedInput, ...] = ()
    crawl_config: CrawlConfig | None = None
    run_id: uuid.UUID | None = None
    max_batches: int = 1
    target_successful_fetches: int = 0
    stop_when_frontier_empty: bool = True
    classify_limit: int = 0
    review_output_path: Path | None = None
    review_limit: int = 200
    review_random_sample: bool = False
    review_sample_strategy: str = "lowest_confidence"
    document_limit: int = 0
    table_limit: int = 0
    force_refresh_classification: bool = False
    refresh_table_extraction: bool = True

    def normalized(self) -> "CampaignBatchConfig":
        if self.max_batches < 1:
            raise ValueError("max_batches must be >= 1")
        if self.target_successful_fetches < 0:
            raise ValueError("target_successful_fetches must be >= 0")
        return replace(
            self,
            seed_urls=normalized_seed_inputs(self.seed_urls),
            crawl_config=self.crawl_config.normalized() if self.crawl_config else None,
        )


@dataclass(frozen=True)
class CampaignBatchResult:
    corpus_id: uuid.UUID
    profile_id: uuid.UUID
    crawl_batches: tuple[CampaignWorkflowResult, ...]
    final_workflow: CampaignWorkflowResult | None
    final_report: WebCorpusReport
    stop_reason: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "corpus_id": str(self.corpus_id),
            "profile_id": str(self.profile_id),
            "stop_reason": self.stop_reason,
            "crawl_batches": [batch.as_dict() for batch in self.crawl_batches],
            "final_workflow": self.final_workflow.as_dict() if self.final_workflow else None,
            "final_report": self.final_report.as_dict(),
        }


def run_campaign_batches(
    *,
    session: Session,
    storage: ObjectStorageBackend,
    client: httpx.Client,
    corpus_id: uuid.UUID,
    profile: WebCorpusCampaignProfile,
    config: CampaignBatchConfig,
) -> CampaignBatchResult:
    batch_config = config.normalized()
    crawl_batches: list[CampaignWorkflowResult] = []
    stop_reason = "no_crawl_requested"

    if batch_config.crawl_config is not None:
        for index in range(batch_config.max_batches):
            report = build_web_corpus_report(
                session=session,
                corpus_id=corpus_id,
                profile=profile,
            )
            stop_reason = _crawl_stop_reason(
                report=report,
                target_successful_fetches=batch_config.target_successful_fetches,
                stop_when_frontier_empty=(
                    batch_config.stop_when_frontier_empty
                    and (index > 0 or not batch_config.seed_urls)
                ),
            )
            if stop_reason != "continue":
                break
            crawl_config = _crawl_config_for_batch(
                config=batch_config.crawl_config,
                report=report,
                target_successful_fetches=batch_config.target_successful_fetches,
            )
            result = run_campaign_workflow(
                session=session,
                storage=storage,
                client=client,
                corpus_id=corpus_id,
                profile=profile,
                config=CampaignWorkflowConfig(
                    seed_urls=batch_config.seed_urls if index == 0 else (),
                    crawl_config=crawl_config,
                ),
            )
            crawl_batches.append(result)
            report = build_web_corpus_report(
                session=session,
                corpus_id=corpus_id,
                profile=profile,
            )
            stop_reason = _crawl_stop_reason(
                report=report,
                target_successful_fetches=batch_config.target_successful_fetches,
                stop_when_frontier_empty=batch_config.stop_when_frontier_empty,
            )
            if stop_reason != "continue":
                break
        else:
            stop_reason = "max_batches_reached"

    final_workflow = _run_final_workflow(
        session=session,
        storage=storage,
        client=client,
        corpus_id=corpus_id,
        profile=profile,
        config=batch_config,
    )
    final_report = build_web_corpus_report(
        session=session,
        corpus_id=corpus_id,
        profile=profile,
    )
    return CampaignBatchResult(
        corpus_id=corpus_id,
        profile_id=profile.id,
        crawl_batches=tuple(crawl_batches),
        final_workflow=final_workflow,
        final_report=final_report,
        stop_reason=stop_reason,
    )


def _crawl_config_for_batch(
    *,
    config: CrawlConfig,
    report: WebCorpusReport,
    target_successful_fetches: int,
) -> CrawlConfig:
    if not target_successful_fetches:
        return config
    successful_fetches = int(report.totals.get("successful_fetches", 0))
    remaining = target_successful_fetches - successful_fetches
    if remaining <= 0:
        return config
    return replace(config, max_pages=min(config.max_pages, remaining)).normalized()


def _run_final_workflow(
    *,
    session: Session,
    storage: ObjectStorageBackend,
    client: httpx.Client,
    corpus_id: uuid.UUID,
    profile: WebCorpusCampaignProfile,
    config: CampaignBatchConfig,
) -> CampaignWorkflowResult | None:
    if not any(
        (
            config.classify_limit,
            config.review_output_path,
            config.document_limit,
            config.table_limit,
        )
    ):
        return None
    return run_campaign_workflow(
        session=session,
        storage=storage,
        client=client,
        corpus_id=corpus_id,
        profile=profile,
        config=CampaignWorkflowConfig(
            run_id=config.run_id if not config.crawl_config else None,
            classify_limit=config.classify_limit,
            review_output_path=config.review_output_path,
            review_limit=config.review_limit,
            review_random_sample=config.review_random_sample,
            review_sample_strategy=config.review_sample_strategy,
            document_limit=config.document_limit,
            table_limit=config.table_limit,
            force_refresh_classification=config.force_refresh_classification,
            refresh_table_extraction=config.refresh_table_extraction,
        ),
    )


def _crawl_stop_reason(
    *,
    report: WebCorpusReport,
    target_successful_fetches: int,
    stop_when_frontier_empty: bool,
) -> str:
    if (
        target_successful_fetches
        and report.totals["successful_fetches"] >= target_successful_fetches
    ):
        return "target_successful_fetches_reached"
    queued = report.frontier_status_counts.get("queued", 0)
    if stop_when_frontier_empty and queued == 0:
        return "frontier_empty"
    return "continue"


__all__ = ["CampaignBatchConfig", "CampaignBatchResult", "run_campaign_batches"]
