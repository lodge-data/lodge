"""Run a profile-defined web corpus campaign workflow."""

from __future__ import annotations

import argparse
import json
import logging
import sys
import uuid
from pathlib import Path

import httpx
from sqlmodel import Session, create_engine

from backend.config import settings
from backend.models.web_corpus import WebCorpus
from backend.modules.object_storage.factory import get_object_storage
from backend.modules.web_corpus.campaign_batch import CampaignBatchConfig, run_campaign_batches
from backend.modules.web_corpus.campaign_profile import get_campaign_profile
from backend.modules.web_corpus.config import CrawlConfig
from backend.modules.web_corpus.frontier_feedback import frontier_feedback_from_report
from backend.modules.web_corpus.reporting import build_web_corpus_report
from backend.modules.web_corpus.seed_lineage import parse_seed_line
from backend.modules.web_corpus.service import rescore_queued_frontier, reset_stale_fetching_urls
from backend.modules.web_corpus.storage_safety import (
    WebCorpusStoragePostureError,
    validate_large_crawl_storage_posture,
    validate_local_crawl_disk_headroom,
)

logger = logging.getLogger(__name__)


def _engine():
    sync_url = settings.database_url.replace("+asyncpg", "")
    return create_engine(sync_url, pool_pre_ping=True)


def _parse_uuid(raw: str) -> uuid.UUID:
    try:
        return uuid.UUID(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _seed_urls(args: argparse.Namespace) -> list[str | dict[str, object]]:
    seeds: list[str | dict[str, object]] = list(args.seed or [])
    for seed_file in args.seed_file or []:
        for line in Path(seed_file).read_text(encoding="utf-8").splitlines():
            seed = parse_seed_line(line)
            if seed is not None:
                seeds.append(seed)
    return seeds


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus-id", type=_parse_uuid, required=True)
    profile = parser.add_mutually_exclusive_group(required=True)
    profile.add_argument("--profile-id", type=_parse_uuid)
    profile.add_argument("--profile-name")
    parser.add_argument("--run-id", type=_parse_uuid)
    parser.add_argument("--seed", action="append")
    parser.add_argument(
        "--seed-file",
        action="append",
        help=(
            "File containing seed URLs or JSON objects, one per line. "
            "Blank lines and # comments are ignored."
        ),
    )
    parser.add_argument("--crawl-pages", type=int, default=0)
    parser.add_argument("--crawl-batches", type=int, default=1)
    parser.add_argument("--target-successful-fetches", type=int, default=0)
    parser.add_argument("--max-response-bytes", type=int, default=5_000_000)
    parser.add_argument(
        "--allow-unencrypted-object-storage",
        action="store_true",
        help=(
            "Allow a large raw crawl without LODGE_OBJECT_STORAGE_ENCRYPTION_KEY. "
            "Use only for deliberate local validation."
        ),
    )
    parser.add_argument("--continue-on-empty-frontier", action="store_true")
    parser.add_argument("--max-depth", type=int)
    parser.add_argument("--timeout", type=float, default=20.0)
    parser.add_argument("--min-frontier-score", type=float, default=0.0)
    parser.add_argument(
        "--rescore-frontier",
        action="store_true",
        help="Recompute scores for queued frontier URLs before crawling.",
    )
    parser.add_argument(
        "--feedback-frontier",
        action="store_true",
        help="When rescoring, penalize queued URLs using this corpus's duplicate/noise report.",
    )
    parser.add_argument(
        "--rescore-frontier-limit",
        type=int,
        help="Maximum queued frontier URLs to rescore before crawling.",
    )
    parser.add_argument("--allow-external-hosts", action="store_true")
    parser.add_argument(
        "--allow-private-network-targets",
        action="store_true",
        help="Allow localhost/private-network fetches. Use only for controlled internal tests.",
    )
    parser.add_argument("--ignore-robots", action="store_true")
    parser.add_argument(
        "--reset-stale-fetching-seconds",
        type=int,
        help=(
            "Requeue frontier rows stuck in fetching longer than this many seconds before crawling."
        ),
    )
    parser.add_argument("--classify-limit", type=int, default=0)
    parser.add_argument("--review-output", type=Path)
    parser.add_argument("--review-limit", type=int, default=200)
    parser.add_argument("--review-random-sample", action="store_true")
    parser.add_argument(
        "--review-sample-strategy",
        choices=("lowest_confidence", "random", "action_stratified"),
        default="lowest_confidence",
    )
    parser.add_argument("--document-limit", type=int, default=0)
    parser.add_argument("--table-limit", type=int, default=0)
    parser.add_argument("--force-refresh-classification", action="store_true")
    parser.add_argument("--no-refresh-table-extraction", action="store_true")
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args(argv)
    if args.crawl_pages < 0:
        parser.error("--crawl-pages must be >= 0")
    if args.crawl_batches < 1:
        parser.error("--crawl-batches must be >= 1")
    if args.target_successful_fetches < 0:
        parser.error("--target-successful-fetches must be >= 0")
    if args.max_response_bytes < 1024:
        parser.error("--max-response-bytes must be at least 1024")
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    if args.rescore_frontier_limit is not None and args.rescore_frontier_limit < 1:
        parser.error("--rescore-frontier-limit must be >= 1")
    planned_fetch_budget = 0
    if args.crawl_pages:
        planned_fetch_budget = max(
            args.crawl_pages * args.crawl_batches,
            args.target_successful_fetches,
        )
    try:
        validate_large_crawl_storage_posture(
            object_storage_encryption_key=settings.object_storage_encryption_key,
            planned_fetch_budget=planned_fetch_budget,
            allow_unencrypted_object_storage=args.allow_unencrypted_object_storage,
        )
        validate_local_crawl_disk_headroom(
            object_storage_backend=settings.object_storage_backend,
            storage_root=settings.storage_root,
            object_storage_local_root=settings.object_storage_local_root,
            planned_fetch_budget=planned_fetch_budget,
            max_response_bytes=args.max_response_bytes,
            min_free_disk_mib=settings.web_corpus_min_free_disk_mib,
            disk_safety_multiplier=settings.web_corpus_disk_safety_multiplier,
        )
    except WebCorpusStoragePostureError as exc:
        parser.error(str(exc))
    return args


def _crawl_config(
    args: argparse.Namespace,
    *,
    frontier_feedback=None,
) -> CrawlConfig | None:
    if not args.crawl_pages:
        return None
    return CrawlConfig(
        max_pages=args.crawl_pages,
        max_depth=args.max_depth,
        request_timeout_seconds=args.timeout,
        max_response_bytes=args.max_response_bytes,
        min_frontier_score=args.min_frontier_score,
        frontier_feedback=frontier_feedback,
        same_host_only=not args.allow_external_hosts,
        enforce_public_network_targets=not args.allow_private_network_targets,
        respect_robots=not args.ignore_robots,
    )


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(list(argv or sys.argv[1:]))
    logging.basicConfig(level=getattr(logging, args.log_level.upper(), logging.INFO))
    with Session(_engine()) as session, httpx.Client() as client:
        profile = get_campaign_profile(
            session=session,
            corpus_id=args.corpus_id,
            profile_id=args.profile_id,
            name=args.profile_name,
        )
        frontier_feedback = None
        if args.feedback_frontier:
            report = build_web_corpus_report(
                session=session,
                corpus_id=args.corpus_id,
                profile=profile,
            ).as_dict()
            frontier_feedback = frontier_feedback_from_report(report)
            logger.info("frontier feedback: %s", frontier_feedback.as_dict())
        if args.reset_stale_fetching_seconds:
            corpus = session.get(WebCorpus, args.corpus_id)
            if corpus is None:
                raise SystemExit(f"web corpus {args.corpus_id} does not exist")
            reset_count = reset_stale_fetching_urls(
                session,
                corpus=corpus,
                older_than_seconds=args.reset_stale_fetching_seconds,
            )
            session.commit()
            logger.info("reset %d stale fetching URL(s)", reset_count)
        if args.rescore_frontier:
            corpus = session.get(WebCorpus, args.corpus_id)
            if corpus is None:
                raise SystemExit(f"web corpus {args.corpus_id} does not exist")
            rescore_count = rescore_queued_frontier(
                session,
                corpus=corpus,
                focus_terms=tuple(profile.focus_terms_json or ()),
                feedback=frontier_feedback,
                limit=args.rescore_frontier_limit,
            )
            session.commit()
            logger.info("rescored %d queued frontier URL(s)", rescore_count)
        result = run_campaign_batches(
            session=session,
            storage=get_object_storage(),
            client=client,
            corpus_id=args.corpus_id,
            profile=profile,
            config=CampaignBatchConfig(
                seed_urls=tuple(_seed_urls(args)),
                crawl_config=_crawl_config(args, frontier_feedback=frontier_feedback),
                run_id=args.run_id,
                max_batches=args.crawl_batches,
                target_successful_fetches=args.target_successful_fetches,
                stop_when_frontier_empty=not args.continue_on_empty_frontier,
                classify_limit=args.classify_limit,
                review_output_path=args.review_output,
                review_limit=args.review_limit,
                review_random_sample=args.review_random_sample,
                review_sample_strategy=args.review_sample_strategy,
                document_limit=args.document_limit,
                table_limit=args.table_limit,
                force_refresh_classification=args.force_refresh_classification,
                refresh_table_extraction=not args.no_refresh_table_extraction,
            ),
        )
    print(json.dumps(result.as_dict(), indent=2, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
