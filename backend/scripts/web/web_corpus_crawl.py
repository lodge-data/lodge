"""Run a bounded private web-corpus crawl.

The crawl writes the lake primitives first: deduplicated scored frontier rows,
append-only fetch metadata, observed link lineage, and raw/text/markdown/
structured blobs in object storage. Use ``backend.scripts.web.web_corpus_sync`` to
materialize high-quality fetched pages into normal Lodge Document assets.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import uuid
from dataclasses import asdict
from pathlib import Path

import httpx
from sqlmodel import Session, create_engine

from backend.config import settings
from backend.models.web_corpus import WebCorpus
from backend.modules.object_storage.factory import get_object_storage
from backend.modules.web_corpus.campaign_profile import get_campaign_profile
from backend.modules.web_corpus.config import CrawlConfig
from backend.modules.web_corpus.crawler import WebCrawler
from backend.modules.web_corpus.frontier_feedback import frontier_feedback_from_report
from backend.modules.web_corpus.reporting import build_web_corpus_report
from backend.modules.web_corpus.seed_lineage import parse_seed_line
from backend.modules.web_corpus.service import (
    create_corpus,
    queued_frontier_count,
    rescore_queued_frontier,
    reset_stale_fetching_urls,
)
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
    seeds: list[str | dict[str, object]] = []
    seeds.extend(args.seed or [])
    for seed_file in args.seed_file or []:
        for line in Path(seed_file).read_text().splitlines():
            seed = parse_seed_line(line)
            if seed is not None:
                seeds.append(seed)
    return seeds


def _config_from_args(
    args: argparse.Namespace,
    *,
    profile_quality_terms: tuple[str, ...] = (),
    frontier_feedback=None,
) -> CrawlConfig:
    quality_terms = tuple(args.quality_term or ()) or profile_quality_terms
    return CrawlConfig(
        max_pages=args.max_pages,
        max_depth=args.max_depth,
        request_timeout_seconds=args.timeout,
        max_response_bytes=args.max_response_bytes,
        max_links_per_page=args.max_links_per_page,
        frontier_candidate_batch_size=args.frontier_candidate_batch_size,
        frontier_max_requests_per_host_batch=args.frontier_max_requests_per_host_batch,
        min_frontier_score=args.min_frontier_score,
        frontier_quality_terms=quality_terms,
        frontier_feedback=frontier_feedback,
        same_host_only=not args.allow_external_hosts,
        allowed_hosts=tuple(args.allowed_host or ()),
        enforce_public_network_targets=not args.allow_private_network_targets,
        respect_robots=not args.ignore_robots,
        strict_robots=not args.non_strict_robots,
        user_agent=args.user_agent,
        default_min_fetch_interval_seconds=args.min_fetch_interval,
    ).normalized()


def _config_json(config: CrawlConfig) -> dict[str, object]:
    payload = asdict(config)
    payload["allowed_hosts"] = list(config.allowed_hosts)
    return payload


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--corpus-id", type=_parse_uuid, help="Existing web_corpus id to crawl.")
    target.add_argument(
        "--create-corpus",
        metavar="NAME",
        help="Create a corpus in --project-id before crawling.",
    )
    parser.add_argument("--project-id", type=_parse_uuid, help="Required with --create-corpus.")
    parser.add_argument("--description", help="Optional description for --create-corpus.")
    profile = parser.add_mutually_exclusive_group()
    profile.add_argument("--profile-id", type=_parse_uuid)
    profile.add_argument("--profile-name")
    parser.add_argument("--seed", action="append", help="Seed URL. May be passed multiple times.")
    parser.add_argument(
        "--seed-file",
        action="append",
        help=(
            "File containing seed URLs or JSON objects, one per line. "
            "Blank lines and # comments are ignored."
        ),
    )
    parser.add_argument("--max-pages", type=int, default=1000)
    parser.add_argument(
        "--allow-unencrypted-object-storage",
        action="store_true",
        help=(
            "Allow a large raw crawl without LODGE_OBJECT_STORAGE_ENCRYPTION_KEY. "
            "Use only for deliberate local validation."
        ),
    )
    parser.add_argument(
        "--max-depth",
        type=int,
        default=None,
        help="Optional link-depth cap. Omit to let max-pages and frontier state control the run.",
    )
    parser.add_argument("--timeout", type=float, default=20.0)
    parser.add_argument("--max-response-bytes", type=int, default=5_000_000)
    parser.add_argument("--max-links-per-page", type=int, default=2_000)
    parser.add_argument("--frontier-candidate-batch-size", type=int, default=500)
    parser.add_argument("--frontier-max-requests-per-host-batch", type=int, default=5)
    parser.add_argument("--min-frontier-score", type=float, default=0.0)
    parser.add_argument(
        "--rescore-frontier",
        action="store_true",
        help="Recompute quality scores for queued URLs before crawling.",
    )
    parser.add_argument(
        "--feedback-frontier",
        action="store_true",
        help="When rescoring, penalize queued URLs using this corpus's duplicate/noise report.",
    )
    parser.add_argument(
        "--rescore-frontier-limit",
        type=int,
        help="Maximum queued URLs to rescore before crawling.",
    )
    parser.add_argument(
        "--reset-stale-fetching-seconds",
        type=int,
        help="Requeue frontier rows stuck in fetching longer than this many seconds.",
    )
    parser.add_argument(
        "--quality-term",
        action="append",
        help="Optional topical term used by the generic frontier scorer. May repeat.",
    )
    parser.add_argument(
        "--allow-external-hosts",
        action="store_true",
        help="Allow discovered links to leave the source host.",
    )
    parser.add_argument(
        "--allowed-host",
        action="append",
        help="Restrict fetches to this host. May be passed multiple times.",
    )
    parser.add_argument(
        "--allow-private-network-targets",
        action="store_true",
        help="Allow localhost/private-network fetches. Use only for controlled internal tests.",
    )
    parser.add_argument("--ignore-robots", action="store_true")
    parser.add_argument(
        "--non-strict-robots",
        action="store_true",
        help="Allow fetches when robots.txt cannot be retrieved.",
    )
    parser.add_argument("--min-fetch-interval", type=float, default=0.0)
    parser.add_argument(
        "--user-agent",
        default="LodgeWebCorpusBot/0.1 (+https://joinlodge.com)",
    )
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args(argv)
    if args.create_corpus and args.project_id is None:
        parser.error("--project-id is required with --create-corpus")
    if args.create_corpus and (args.profile_id or args.profile_name):
        parser.error("profile-based crawl requires an existing --corpus-id")
    if args.quality_term and (args.profile_id or args.profile_name):
        parser.error("profile-based crawl cannot be mixed with --quality-term")
    if args.max_pages < 1:
        parser.error("--max-pages must be >= 1")
    try:
        validate_large_crawl_storage_posture(
            object_storage_encryption_key=settings.object_storage_encryption_key,
            planned_fetch_budget=args.max_pages,
            allow_unencrypted_object_storage=args.allow_unencrypted_object_storage,
        )
        validate_local_crawl_disk_headroom(
            object_storage_backend=settings.object_storage_backend,
            storage_root=settings.storage_root,
            object_storage_local_root=settings.object_storage_local_root,
            planned_fetch_budget=args.max_pages,
            max_response_bytes=args.max_response_bytes,
            min_free_disk_mib=settings.web_corpus_min_free_disk_mib,
            disk_safety_multiplier=settings.web_corpus_disk_safety_multiplier,
        )
    except WebCorpusStoragePostureError as exc:
        parser.error(str(exc))
    return args


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(list(argv or sys.argv[1:]))
    logging.basicConfig(level=getattr(logging, args.log_level.upper(), logging.INFO))
    seeds = _seed_urls(args)

    with Session(_engine()) as session, httpx.Client() as client:
        if args.create_corpus:
            config = _config_from_args(args)
            corpus = create_corpus(
                session,
                project_id=args.project_id,
                name=args.create_corpus,
                description=args.description,
                default_crawl_config=_config_json(config),
            )
            session.commit()
            session.refresh(corpus)
            logger.info("created web corpus %s", corpus.id)
        else:
            existing = session.get(WebCorpus, args.corpus_id)
            if existing is None:
                raise SystemExit(f"web corpus {args.corpus_id} does not exist")
            corpus = existing
            profile_terms: tuple[str, ...] = ()
            if args.profile_id or args.profile_name:
                profile = get_campaign_profile(
                    session=session,
                    corpus_id=corpus.id,
                    profile_id=args.profile_id,
                    name=args.profile_name,
                )
                profile_terms = tuple(profile.focus_terms_json)
            config = _config_from_args(args, profile_quality_terms=profile_terms)
        corpus_id = corpus.id
        if args.reset_stale_fetching_seconds:
            reset_count = reset_stale_fetching_urls(
                session,
                corpus=corpus,
                older_than_seconds=args.reset_stale_fetching_seconds,
            )
            session.commit()
            logger.info("reset %d stale fetching URL(s)", reset_count)
        feedback = None
        if args.feedback_frontier:
            report = build_web_corpus_report(session=session, corpus_id=corpus.id).as_dict()
            feedback = frontier_feedback_from_report(report)
            logger.info("frontier feedback: %s", feedback.as_dict())
            config = _config_from_args(
                args,
                profile_quality_terms=config.frontier_quality_terms,
                frontier_feedback=feedback,
            )
        if args.rescore_frontier:
            rescored = rescore_queued_frontier(
                session,
                corpus=corpus,
                focus_terms=config.frontier_quality_terms,
                feedback=feedback,
                limit=args.rescore_frontier_limit,
            )
            session.commit()
            logger.info("rescored %d queued frontier URL(s)", rescored)

        crawler = WebCrawler(
            session=session,
            storage=get_object_storage(),
            client=client,
            config=config,
        )
        result = crawler.run(corpus_id=corpus_id, seed_urls=seeds or None)
        remaining = queued_frontier_count(session, corpus_id)

    print(
        json.dumps(
            {
                "corpus_id": str(corpus_id),
                "run_id": str(result.run_id),
                "fetched_count": result.fetched_count,
                "failed_count": result.failed_count,
                "skipped_count": result.skipped_count,
                "discovered_count": result.discovered_count,
                "queued_count": result.queued_count,
                "remaining_queued_count": remaining,
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
