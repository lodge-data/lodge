"""Evaluate readiness gates for a web corpus campaign."""

from __future__ import annotations

import argparse
import json
import sys
import uuid

from sqlmodel import Session, create_engine

from backend.config import settings
from backend.modules.web_corpus.campaign_profile import get_campaign_profile
from backend.modules.web_corpus.quality_gate import (
    WebCorpusQualityGateConfig,
    evaluate_quality_gate,
)
from backend.modules.web_corpus.reporting import build_web_corpus_report


def _engine():
    sync_url = settings.database_url.replace("+asyncpg", "")
    return create_engine(sync_url, pool_pre_ping=True)


def _parse_uuid(raw: str) -> uuid.UUID:
    try:
        return uuid.UUID(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus-id", type=_parse_uuid, required=True)
    profile = parser.add_mutually_exclusive_group()
    profile.add_argument("--profile-id", type=_parse_uuid)
    profile.add_argument("--profile-name")
    parser.add_argument("--min-successful-fetches", type=int, default=0)
    parser.add_argument("--min-fetched-hosts", type=int, default=0)
    parser.add_argument("--min-classifications", type=int, default=0)
    parser.add_argument("--min-reviewed", type=int, default=0)
    parser.add_argument("--min-action-accuracy", type=float, default=0.0)
    parser.add_argument("--min-label-precision", type=float, default=0.0)
    parser.add_argument("--min-label-recall", type=float, default=0.0)
    parser.add_argument("--min-materialized-assets", type=int, default=0)
    parser.add_argument("--max-top-host-successful-fetch-share", type=float, default=1.0)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(list(argv or sys.argv[1:]))
    with Session(_engine()) as session:
        profile = None
        if args.profile_id or args.profile_name:
            profile = get_campaign_profile(
                session=session,
                corpus_id=args.corpus_id,
                profile_id=args.profile_id,
                name=args.profile_name,
            )
        report = build_web_corpus_report(
            session=session,
            corpus_id=args.corpus_id,
            profile=profile,
        )
    result = evaluate_quality_gate(
        report,
        WebCorpusQualityGateConfig(
            min_successful_fetches=args.min_successful_fetches,
            min_fetched_hosts=args.min_fetched_hosts,
            min_classifications=args.min_classifications,
            min_reviewed=args.min_reviewed,
            min_action_accuracy=args.min_action_accuracy,
            min_label_precision=args.min_label_precision,
            min_label_recall=args.min_label_recall,
            min_materialized_assets=args.min_materialized_assets,
            max_top_host_successful_fetch_share=args.max_top_host_successful_fetch_share,
        ),
    )
    print(json.dumps(result.as_dict(), indent=2, sort_keys=True))
    return 0 if result.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
